"""Optional twelve-hour exit for the one-shot GBPUSD DEMO trial."""

import json
import logging
import math
import sqlite3
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from conservative_risk import (
    count_scheduled_rollovers, swap_debit_only, swap_reserve_details, value_swap_in_account_currency,
)
from demo_sessions import CalendarError, dated_rollovers, plan_position, session_kind


SYMBOL = "GBPUSD"
SERVER = "ICMarketsSC-Demo"
HORIZON = timedelta(hours=12)
FILL_TIME_LIMIT = timedelta(minutes=2)
OBSERVED_DEAL_OFFSETS = [0, 2, 3]
TRIAL_CLOSE_BUFFER = timedelta(minutes=15)
TRIAL_FILL_COVERAGE = FILL_TIME_LIMIT + timedelta(seconds=6)
LOT_TOLERANCE = 1e-8
logger = logging.getLogger(__name__)


class Blocked(ValueError):
    pass


class Disconnected(Blocked):
    pass


class CloseMarketUnavailable(Blocked):
    pass


def utc(value):
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    if not isinstance(value, datetime) or value.utcoffset() != timedelta(0):
        raise Blocked("verified_utc_required")
    return value.astimezone(timezone.utc)


def positive(value):
    value = float(value)
    if not math.isfinite(value) or value <= 0:
        raise Blocked("invalid_position_value")
    return value


def position_key(position):
    return (position.ticket, position.identifier, position.symbol, position.magic, position.type, position.volume)


def deal_snapshot(deal):
    snapshot = {}
    for name in ("ticket", "order", "position_id", "entry", "type", "reason", "time", "time_msc",
                 "volume", "price", "sl", "tp", "commission", "fee", "swap", "profit"):
        value = getattr(deal, name, None)
        snapshot[name] = value if type(value) in (int, float) and math.isfinite(value) else None
    return snapshot


def evidence_window(evidence, now, until=None):
    if not isinstance(evidence, dict) or not str(evidence.get("source") or "").strip():
        raise Blocked("time_limit_evidence_missing")
    start, end = utc(evidence.get("valid_from_utc")), utc(evidence.get("valid_until_utc"))
    if not start <= now <= (until or now) < end:
        raise Blocked("time_limit_evidence_outside_validity")
    return start, end


def market_open(calendar, now, through=None):
    if isinstance(calendar, dict) and "periods_utc" in calendar:
        if through is not None:
            raise Blocked("dated_session_requires_exposure_plan")
        return session_kind(calendar, now) == "open"
    start, end = evidence_window(calendar, now, through)
    intervals = []
    for raw_open, raw_close in calendar.get("sessions_utc", []):
        left, right = utc(raw_open), utc(raw_close)
        if not start <= left < right <= end or (intervals and left < intervals[-1][1]):
            raise Blocked("invalid_session_calendar")
        intervals.append((left, right))
    return any(left <= now <= (through or now) < right for left, right in intervals)


@dataclass(frozen=True)
class Authorization:
    enabled: bool
    mode: str
    real_allowed: bool
    conservative_enabled: bool
    login: int
    previous_login: int | None
    server: str
    namespace: str
    approved_namespace: str | None
    magic: int

    def valid(self):
        return (
            self.enabled is True and self.mode == "demo" and self.real_allowed is False
            and self.conservative_enabled is True and self.server == SERVER
            and type(self.login) is int and self.login > 0 and self.login != self.previous_login
            and bool(self.namespace) and self.namespace == self.approved_namespace
        )


class TimeLimit:
    def __init__(self, api, authorization, path, evidence, calibrate, filling_mode, deviation, *,
                 now=lambda: datetime.now(timezone.utc), load_trial=None):
        self.api = api
        self.auth = authorization
        self.path = Path(path)
        self.evidence = evidence if isinstance(evidence, dict) else {}
        self.calibrate = calibrate
        self.filling_mode = filling_mode
        self.deviation = deviation
        self.now = now
        self.load_trial = load_trial

    def account(self):
        if not self.auth.valid():
            raise Blocked("time_limit_authorization_not_configured")
        terminal = self.api.terminal_info()
        if terminal is None or getattr(terminal, "connected", False) is not True:
            raise Disconnected("terminal_disconnected")
        account = self.api.account_info()
        if (
            account is None or getattr(account, "server", None) != SERVER
            or getattr(account, "login", None) != self.auth.login
            or getattr(account, "trade_mode", None) != self.api.ACCOUNT_TRADE_MODE_DEMO
            or getattr(account, "currency", None) != "USD"
        ):
            raise Blocked("time_limit_wrong_account")
        if (getattr(terminal, "trade_allowed", False) is not True
                or getattr(terminal, "tradeapi_disabled", True) is not False
                or getattr(account, "trade_allowed", False) is not True
                or getattr(account, "trade_expert", False) is not True):
            raise Blocked("automated_trading_not_permitted")
        if getattr(account, "margin_mode", None) not in (
            self.api.ACCOUNT_MARGIN_MODE_RETAIL_HEDGING, self.api.ACCOUNT_MARGIN_MODE_RETAIL_NETTING,
            self.api.ACCOUNT_MARGIN_MODE_EXCHANGE,
        ):
            raise Blocked("unknown_margin_mode")
        return account

    def validate_entry(self, symbol, info, tick, costs):
        account = self.account()
        if symbol != SYMBOL or info.name != SYMBOL:
            raise Blocked("time_limit_gbpusd_only")
        if self.read() is not None:
            raise Blocked("time_limit_trial_already_recorded")
        now = utc(self.now())
        live_clock = self.calibrate(tick, now, SYMBOL, SERVER)
        if not live_clock or not -1 <= float(live_clock["age_seconds"]) <= 5:
            raise Blocked("entry_quote_stale_or_unverified")
        deadline = now + HORIZON
        latest_deadline = deadline + FILL_TIME_LIMIT
        clock = self.evidence.get("deal_clock")
        evidence_window(clock, now, now + FILL_TIME_LIMIT)
        if not ((type(clock.get("offset_hours")) is int and clock["offset_hours"] in OBSERVED_DEAL_OFFSETS)
                or clock.get("offset_candidates_hours") == OBSERVED_DEAL_OFFSETS):
            raise Blocked("deal_clock_offset_not_verified")
        calendar = self.evidence.get("market")
        dated = isinstance(calendar, dict) and "periods_utc" in calendar
        funded_until, extra_unit, dated_events = latest_deadline, 0, None
        if dated:
            funded_until, extra_unit = plan_position(
                calendar, now, HORIZON, TRIAL_FILL_COVERAGE, TRIAL_CLOSE_BUFFER,
            )
            dated_events = dated_rollovers(calendar["rollovers_utc"], now, funded_until, include_start=True)
        elif not market_open(calendar, now) or not market_open(calendar, deadline, latest_deadline):
            raise Blocked("entry_or_projected_expiry_outside_market_session")
        self._verify_close_mode(account)
        swap = self.check_swap_terms(info, now, funded_until)
        avoid_rollover = not dated and swap.get("single_session_trial") is True
        if avoid_rollover and not market_open(calendar, now, latest_deadline + TRIAL_CLOSE_BUFFER):
            raise Blocked("trial_deadline_outside_continuous_session")
        if dated:
            baseline = swap_reserve_details(costs, "USD", "BUY")
            units = max(baseline["rollover_units_covered"], dated_events["weighted_units"]) + extra_unit
            reserves = {}
            for side in ("BUY", "SELL"):
                prior = swap_reserve_details(costs, "USD", side)
                reserves[side] = max(prior["reserve_per_lot"],
                                     math.ceil(prior["worst_case_debit_per_rollover"] * units))
            costs = dict(
                costs, swap_reserve_by_direction=reserves, swap_rollover_units_covered=units,
                swap_rollovers_covered=max(baseline["rollovers_covered"], dated_events["event_count"]),
                swap_funded_until_utc=funded_until.isoformat(), swap_delay_buffer_units=extra_unit,
                swap_dated_rollovers_utc=[[event["utc"], event["units"]] for event in dated_events["events"]],
                swap_calendar_source=calendar["source"],
            )
        for direction, rate, price in (("BUY", info.swap_long, tick.ask), ("SELL", info.swap_short, tick.bid)):
            reserve = swap_reserve_details(costs, "USD", direction)
            schedule = {
                "timezone_name": reserve["rollover_timezone"], "rollover_hour": reserve["rollover_hour"],
                "rollover_minute": reserve["rollover_minute"], "weekdays": list(reserve["rollover_weekdays"]),
                "triple_weekday": reserve["triple_rollover_weekday"],
            }
            if (reserve["horizon_hours"] != 12 or schedule != swap.get("schedule")
                    or (schedule["triple_weekday"] + 1) % 7 != swap["triple_day_mt5"]):
                raise Blocked("swap_calendar_or_horizon_not_authorized")
            events = dated_events if dated else count_scheduled_rollovers(now, latest_deadline, **schedule)
            if avoid_rollover and events["event_count"]:
                raise Blocked("trial_projected_rollover")
            debit = swap_debit_only(value_swap_in_account_currency(
                self.api, symbol=SYMBOL, direction=direction, raw_value=rate, swap_mode="points",
                account_currency="USD", reference_price=price, point=info.point,
            ))
            if (events["event_count"] > reserve["rollovers_covered"]
                    or events["weighted_units"] > reserve["rollover_units_covered"]
                    or debit > reserve["worst_case_debit_per_rollover"]
                    or debit * events["weighted_units"] > reserve["reserve_per_lot"]):
                raise Blocked("swap_reserve_insufficient_for_horizon")
        # Prove that the local journal can be written before reserving an entry.
        with closing(self._store()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if self._read(db) is not None:
                raise Blocked("time_limit_trial_already_recorded")
            db.execute("INSERT INTO audit VALUES (?, ?, ?)", (now.isoformat(), "entry_time_checks_passed",
                       json.dumps({"swap_funded_until_utc": funded_until.isoformat(),
                                   "swap_delay_buffer_units": extra_unit})))
        return costs

    def _verify_close_mode(self, account):
        market = self.evidence.get("market")
        if (account.margin_mode != self.api.ACCOUNT_MARGIN_MODE_RETAIL_HEDGING
                and (not isinstance(market, dict) or market.get("netting_ticket_close_verified") is not True)):
            raise Blocked("netting_ticket_bound_close_not_verified")

    def check_swap_terms(self, info, now, until):
        swap = self.evidence.get("swap")
        evidence_window(swap, now, max(now, until))
        calendar = self.evidence.get("market")
        dated = (swap.get("dated_calendar_trial") is True and isinstance(calendar, dict)
                 and "periods_utc" in calendar)
        if (swap.get("regular_schedule_without_exceptions_verified") is not True
                and swap.get("single_session_trial") is not True and not dated):
            raise Blocked("effective_swap_calendar_exceptions_not_verified")
        if now - utc(swap["valid_from_utc"]) > timedelta(hours=24):
            raise Blocked("directional_swap_evidence_stale")
        if info is None or info.name != SYMBOL or info.swap_mode != 1 or info.swap_rollover3days != swap.get("triple_day_mt5"):
            raise Blocked("broker_swap_mode_or_triple_day_unverified")
        for side, rate in (("BUY", info.swap_long), ("SELL", info.swap_short)):
            if not math.isfinite(float(rate)) or rate != swap.get(side):
                raise Blocked("directional_swap_rate_changed")
        return swap

    def _store(self):
        db = sqlite3.connect(self.path, timeout=3)
        try:
            db.execute("PRAGMA synchronous=FULL")
            db.execute("CREATE TABLE IF NOT EXISTS trial (id INTEGER PRIMARY KEY CHECK(id=1), payload TEXT NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS audit (utc TEXT NOT NULL, event TEXT NOT NULL, payload TEXT NOT NULL)")
        except sqlite3.Error:
            db.close()
            raise
        return db

    def _read(self, db):
        row = db.execute("SELECT payload FROM trial WHERE id=1").fetchone()
        state = json.loads(row[0]) if row else None
        if row and (
            not isinstance(state, dict) or state.get("namespace") != self.auth.namespace
            or state.get("symbol") != SYMBOL or type(state.get("submission_started")) is not bool
            or utc(state.get("expires_utc")) != utc(state.get("fill_utc")) + HORIZON
        ):
            raise Blocked("invalid_persisted_time_limit_state")
        return state

    def read(self):
        if not self.auth.valid() or not self.path.exists():
            return None
        uri = self.path.resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True, timeout=3)) as db:
            return self._read(db)

    @contextmanager
    def emergency_guard(self):
        """Serialize the existing emergency path with timed close reservation."""
        self.account()
        with closing(self._store()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            state = self._read(db)
            if state and state["submission_started"]:
                raise Blocked("time_limit_close_already_reserved")
            yield

    def _record(self, db, state, event, **updates):
        after = {**state, "status": event, **updates}
        if after == state:
            return state
        payload = json.dumps(after, sort_keys=True, allow_nan=False)
        db.execute("INSERT OR REPLACE INTO trial VALUES(1, ?)", (payload,))
        db.execute("INSERT INTO audit VALUES (?, ?, ?)", (utc(self.now()).isoformat(), event, payload))
        if event not in ("tracking", "closed"):
            logger.warning("GBPUSD: vencimiento DEMO ticket=%s estado=%s", state.get("ticket"), event)
        return after

    def _claimed(self, trial):
        request = trial.get("request") or {}
        direction = trial.get("direction")
        order = trial.get("order_ticket")
        if (
            trial.get("attempt_claimed") is not True or trial.get("attempt") != 1
            or trial.get("time_limit_namespace") != self.auth.namespace or trial.get("symbol") != SYMBOL
            or direction not in ("BUY", "SELL") or request.get("magic") != self.auth.magic
            or request.get("symbol") != SYMBOL or request.get("action") != self.api.TRADE_ACTION_DEAL
            or request.get("type") != (self.api.ORDER_TYPE_BUY if direction == "BUY" else self.api.ORDER_TYPE_SELL)
            or type(order) is not int or order <= 0
        ):
            raise Blocked("authorized_entry_claim_not_reconciled")
        return direction, order, positive(request.get("volume")), utc(trial.get("claimed_at_utc"))

    def _fill_time(self, deals, claim, now, clock):
        clock = clock if isinstance(clock, dict) else {}
        fixed = clock.get("offset_hours")
        observed = clock.get("offset_candidates_hours") == OBSERVED_DEAL_OFFSETS
        offsets = OBSERVED_DEAL_OFFSETS if observed else [fixed]
        if any(type(value) is not int or value not in OBSERVED_DEAL_OFFSETS for value in offsets):
            raise Blocked("deal_clock_offset_not_verified")
        raw = []
        claim_ms = claim.replace(microsecond=(claim.microsecond // 1000) * 1000)
        for deal in deals:
            msc = deal.time_msc
            if type(msc) is not int or msc <= 0 or deal.time != msc // 1000:
                raise Blocked("fill_timestamp_inconsistent")
            raw.append(datetime.fromtimestamp(msc / 1000, timezone.utc))
        allowance = timedelta(seconds=1) if observed else timedelta(0)
        matches = []
        for offset in offsets:
            times = [timestamp - timedelta(hours=offset) for timestamp in raw]
            if all(claim_ms - allowance <= value <= min(now, claim + FILL_TIME_LIMIT) + allowance for value in times):
                for value in times:
                    evidence_window(clock, value)
                matches.append(min(times))
        if len(matches) != 1:
            raise Blocked("fill_timestamp_outside_claim")
        return matches[0]

    def register_opening(self, trial, position):
        """Prove ownership and persist the deadline before managing a timed fill."""
        self.account()
        with closing(self._store()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if self._read(db) is not None:
                raise Blocked("time_limit_trial_already_recorded")
            state, observed, _, volume, _ = self._observe(
                dict(trial, position_ticket=position.ticket), None, utc(self.now())
            )
            if observed is None or position_key(observed) != position_key(position):
                raise Blocked("position_changed_before_registration")
            return self._record(db, state, "tracking", volume=volume)

    def verified_managed_position(self, position):
        if position.symbol != SYMBOL:
            return None
        state = self.read()
        if not state or state["status"] == "closed":
            return None
        self.account()
        _, observed, _, _, _ = self._observe(self.load_trial(), state, utc(self.now()))
        if observed is None or position_key(observed) != position_key(position):
            return None
        return state

    def _observe(self, trial, state, now):
        direction, order, requested, claim = self._claimed(trial)
        positions = self.api.positions_get(symbol=SYMBOL)
        orders = self.api.orders_get(symbol=SYMBOL)
        if positions is None or orders is None:
            raise Blocked("position_or_order_snapshot_unavailable")
        if len(positions) > 1:
            raise Blocked("multiple_gbpusd_positions")
        current = positions[0] if positions else None
        if state:
            identifier, ticket = state["position_id"], state["ticket"]
            if (order != state["order"] or direction != state["direction"]
                    or claim.isoformat() != state["claim_utc"]):
                raise Blocked("persisted_trial_mismatch")
        else:
            ticket = trial.get("position_ticket") or trial.get("time_limit_position_candidate")
            if current is not None:
                identifier = getattr(current, "identifier", None)
                if ticket != current.ticket:
                    raise Blocked("position_ticket_not_bound_to_trial")
            else:
                opening = self.api.history_deals_get(ticket=order)
                ids = {d.position_id for d in opening or () if d.order == order and d.entry == self.api.DEAL_ENTRY_IN}
                if len(ids) != 1 or type(ticket) is not int or ticket <= 0:
                    raise Blocked("position_not_uniquely_identified")
                identifier = next(iter(ids))
        if type(identifier) is not int or identifier <= 0:
            raise Blocked("missing_position_identifier")
        if current is not None and (
            current.ticket != ticket or current.identifier != identifier or current.symbol != SYMBOL
            or current.magic != self.auth.magic
            or current.type != (self.api.POSITION_TYPE_BUY if direction == "BUY" else self.api.POSITION_TYPE_SELL)
        ):
            raise Blocked("position_identity_mismatch")

        deals = self.api.history_deals_get(position=identifier)
        if not deals or len({d.ticket for d in deals}) != len(deals):
            raise Blocked("position_history_unavailable_or_duplicate")
        entered, exited = [], []
        own_type = self.api.DEAL_TYPE_BUY if direction == "BUY" else self.api.DEAL_TYPE_SELL
        opposite = self.api.DEAL_TYPE_SELL if direction == "BUY" else self.api.DEAL_TYPE_BUY
        for deal in deals:
            if deal.position_id != identifier or deal.symbol != SYMBOL:
                raise Blocked("position_history_identity_mismatch")
            if (deal.entry == self.api.DEAL_ENTRY_IN and deal.type == own_type
                    and deal.order == order and deal.magic == self.auth.magic):
                entered.append(deal)
            elif deal.entry in (self.api.DEAL_ENTRY_OUT, self.api.DEAL_ENTRY_OUT_BY) and deal.type == opposite:
                exited.append(deal)
            else:
                raise Blocked("position_history_mixed_or_reversed")
        if not entered or (trial.get("deal_ticket") and trial["deal_ticket"] not in {d.ticket for d in entered}):
            raise Blocked("confirmed_entry_deal_missing")
        gross = sum(positive(d.volume) for d in entered)
        net = gross - sum(positive(d.volume) for d in exited)
        observed = positive(current.volume) if current is not None else 0
        if gross > requested + LOT_TOLERANCE or abs(net - observed) > LOT_TOLERANCE:
            raise Blocked("position_volume_not_reconciled")
        entry = sum(positive(d.price) * d.volume for d in entered) / gross
        if state and (set(state["opening_deals"]) != {d.ticket for d in entered}
                      or abs(gross - state["initial_volume"]) > LOT_TOLERANCE
                      or abs(entry - state["entry_price"]) > 1e-9):
            raise Blocked("opening_deals_changed_after_registration")
        if not state:
            clock = trial.get("time_limit_deal_clock")
            fill = self._fill_time(entered, claim, now, clock)
            reference = positive(trial["request"].get("price", entry))
            raw_first = min(deal.time_msc for deal in entered)
            offset = round((raw_first / 1000 - fill.timestamp()) / 3600)
            state = {"namespace": self.auth.namespace, "symbol": SYMBOL, "ticket": ticket,
                     "position_id": identifier, "direction": direction, "order": order,
                     "opening_deals": sorted(d.ticket for d in entered), "entry_price": entry,
                     "initial_volume": gross, "claim_utc": claim.isoformat(), "fill_utc": fill.isoformat(),
                     "expires_utc": (fill + HORIZON).isoformat(), "submission_started": False,
                     "fill_clock_source": clock["source"], "deal_offset_hours": offset,
                     "entry_reference_price": reference,
                     "entry_adverse_slippage_price": (entry - reference) * (1 if direction == "BUY" else -1),
                     "opening_deal_details": sorted((deal_snapshot(d) for d in entered), key=lambda d: d["ticket"])}
        if exited:
            state = dict(state, exit_deal_details=sorted((deal_snapshot(d) for d in exited), key=lambda d: d["ticket"]))
        close_reason = getattr(max(exited, key=lambda d: (d.time_msc, d.ticket)), "reason", None) if exited else None
        return state, current, orders, observed, close_reason

    def _require_close_market(self, now):
        calendar = self.evidence.get("market")
        if isinstance(calendar, dict) and "periods_utc" in calendar:
            try:
                kind = session_kind(calendar, now)
            except CalendarError as exc:
                raise CloseMarketUnavailable(f"overdue_{exc}") from exc
            if kind != "open":
                raise CloseMarketUnavailable(f"overdue_market_closed_{kind}")
        elif not market_open(calendar, now):
            raise Blocked("market_closed_by_verified_calendar")

    def _request(self, state, current, now):
        if now < utc(state["expires_utc"]):
            raise Blocked("expiry_not_reached_on_recheck")
        self._require_close_market(now)
        info = self.api.symbol_info(SYMBOL)
        if info is None or info.name != SYMBOL or info.trade_mode not in (
            self.api.SYMBOL_TRADE_MODE_FULL, self.api.SYMBOL_TRADE_MODE_CLOSEONLY,
            self.api.SYMBOL_TRADE_MODE_LONGONLY, self.api.SYMBOL_TRADE_MODE_SHORTONLY,
        ):
            raise Blocked("symbol_unavailable_or_not_tradeable")
        tick = self.api.symbol_info_tick(SYMBOL)
        clock = self.calibrate(tick, now, SYMBOL, SERVER) if tick is not None else None
        if not clock or not -1 <= float(clock["age_seconds"]) <= 5:
            raise Blocked("close_quote_stale_or_unverified")
        bid, ask = positive(tick.bid), positive(tick.ask)
        if ask < bid:
            raise Blocked("close_quote_crossed")
        filling = self.filling_mode(SYMBOL, info)
        if filling not in (self.api.ORDER_FILLING_FOK, self.api.ORDER_FILLING_IOC):
            raise Blocked("non_resting_fill_policy_unavailable")
        buy = state["direction"] == "BUY"
        request = {"action": self.api.TRADE_ACTION_DEAL, "symbol": SYMBOL, "position": current.ticket,
                   "type": self.api.ORDER_TYPE_SELL if buy else self.api.ORDER_TYPE_BUY,
                   "volume": float(current.volume), "price": bid if buy else ask, "magic": self.auth.magic,
                   "deviation": self.deviation, "comment": "ForexBot expiry", "type_filling": filling,
                   "type_time": self.api.ORDER_TIME_GTC}
        return request, now + timedelta(seconds=5 - float(clock["age_seconds"]))

    def monitor(self, trial):
        if not self.auth.enabled:
            return "disabled"
        if not self.auth.valid():
            return "time_limit_authorization_not_configured"
        now = utc(self.now())
        try:
            account = self.account()
        except Disconnected:
            return self.note_offline()
        except Blocked as exc:
            return str(exc)
        if not trial.get("attempt_claimed") and not self.path.exists():
            return "idle"

        with closing(self._store()) as db:
            with db:
                db.execute("BEGIN IMMEDIATE")
                if self.load_trial:
                    trial = self.load_trial()
                state = self._read(db)
                if state and state["status"] == "closed":
                    return "closed"
                if not state and trial.get("status") == "rejected" and not trial.get("position_ticket"):
                    return "no_fill"
                volume = None
                try:
                    state, position, orders, volume, exit_reason = self._observe(trial, state, now)
                    if position is None:
                        if orders:
                            return self._record(db, state, "position_absent_orders_pending")["status"]
                        reason = {
                            self.api.DEAL_REASON_SL: "SL", self.api.DEAL_REASON_TP: "TP",
                        }.get(exit_reason, "broker_exit")
                        return self._record(db, state, "closed", volume=0, close_reason=reason)["status"]
                    if state["submission_started"]:
                        if volume < state["close_requested_volume"] - LOT_TOLERANCE:
                            return self._record(db, state, "partial_reconciled_manual", volume=volume)["status"]
                        return state["status"]
                    if now < utc(state["expires_utc"]):
                        remaining = utc(state["expires_utc"]) - now
                        alert = "expires_within_15m" if remaining <= timedelta(minutes=15) else (
                            "expires_within_60m" if remaining <= timedelta(hours=1) else "tracking")
                        return self._record(db, state, alert, volume=volume)["status"]
                    if trial.get("emergency_close_attempted") or orders:
                        raise Blocked("existing_or_uncertain_close_or_order")
                    self._verify_close_mode(account)
                    request, _ = self._request(state, position, now)
                    checked = self.api.order_check(request)
                    if checked is None or getattr(checked, "retcode", None) != 0:
                        raise Blocked(f"close_check_rejected:{getattr(checked, 'retcode', None)}")
                    state = self._record(db, state, "submission_reserved", submission_started=True,
                                         close_requested_volume=volume, close_request=request,
                                         close_reserved_utc=utc(self.now()).isoformat())
                except (Blocked, AttributeError, TypeError, ValueError, OverflowError) as exc:
                    if state is not None:
                        if state["submission_started"]:
                            return self._record(db, state, "close_reconciliation_unavailable",
                                                reconciliation_error=str(exc))["status"]
                        details = {"volume": volume} if volume is not None else {}
                        return self._record(db, state, str(exc), **details)["status"]
                    return str(exc)

            # The durable reservation above is committed before the sole send.
            try:
                self.account()
                if self.load_trial:
                    trial = self.load_trial()
                if trial.get("emergency_close_attempted"):
                    raise Blocked("emergency_close_started_before_send")
                send_now = utc(self.now())
                _, current, pending, actual_volume, _ = self._observe(trial, state, send_now)
                if current is None or pending or abs(actual_volume - volume) > LOT_TOLERANCE:
                    raise Blocked("position_changed_before_send")
                fresh_request, quote_expiry = self._request(state, current, utc(self.now()))
                if fresh_request != request:
                    # Read/check the final request again if the quote advanced.
                    check = self.api.order_check(fresh_request)
                    if check is None or getattr(check, "retcode", None) != 0:
                        raise Blocked("fresh_close_check_rejected")
                with db:
                    db.execute("BEGIN IMMEDIATE")
                    locked = self._read(db)
                    if locked["status"] != "submission_reserved":
                        raise Blocked("submission_state_changed_before_send")
                    self._record(db, locked, "close_about_to_send", sent_request=fresh_request)
                positions = self.api.positions_get(symbol=SYMBOL)
                orders = self.api.orders_get(symbol=SYMBOL)
                if (positions is None or orders is None or len(positions) != 1 or orders
                        or position_key(positions[0]) != position_key(current)):
                    raise Blocked("final_position_or_orders_changed_before_send")
                if self.account().margin_mode != account.margin_mode:
                    raise Blocked("margin_mode_changed_before_send")
                checked_at = utc(self.now())
                self._require_close_market(checked_at)
                if not utc(state["expires_utc"]) <= checked_at <= quote_expiry:
                    raise Blocked("expiry_session_or_quote_changed_before_send")
            except Exception as exc:
                with db:
                    db.execute("BEGIN IMMEDIATE")
                    current_state = self._read(db)
                    if current_state["status"] == "closed":
                        return "closed"
                    if isinstance(exc, CloseMarketUnavailable):
                        # This path is before the API send. Preserve the journal and let
                        # a verified reopening run the checks again.
                        return self._record(db, current_state, str(exc), submission_started=False)["status"]
                    return self._record(db, current_state, "close_aborted_manual", detail=str(exc))["status"]
            try:
                result = self.api.order_send(fresh_request)
                code = getattr(result, "retcode", None)
                reason = {
                    self.api.TRADE_RETCODE_DONE: "close_response_pending_reconciliation",
                    self.api.TRADE_RETCODE_DONE_PARTIAL: "close_partial_pending_reconciliation",
                    self.api.TRADE_RETCODE_REJECT: "close_rejected_manual",
                    self.api.TRADE_RETCODE_MARKET_CLOSED: "close_rejected_market_closed_manual",
                }.get(code, "close_response_uncertain")
                evidence = {"retcode": code, "order": getattr(result, "order", None), "deal": getattr(result, "deal", None)}
            except Exception as exc:
                reason, evidence = "close_response_uncertain", {"error_type": type(exc).__name__}
            with db:
                db.execute("BEGIN IMMEDIATE")
                current_state = self._read(db)
                if current_state["status"] == "closed":
                    reason = "closed"
                return self._record(db, current_state, reason, sent_request=fresh_request, broker_response=evidence)["status"]

    def note_offline(self, reason="terminal_disconnected"):
        if self.auth.valid() and self.path.exists():
            with closing(self._store()) as db, db:
                db.execute("BEGIN IMMEDIATE")
                state = self._read(db)
                if state and state["status"] != "closed" and utc(self.now()) >= utc(state["expires_utc"]):
                    return self._record(db, state, f"overdue_{reason}")["status"]
        return reason
