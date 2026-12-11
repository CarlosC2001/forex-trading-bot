"""Focused continuation of the bounded, read-only Task 54 session."""

import json
import time
from datetime import datetime, timedelta

from backtesting.diagnostics import tarea54_readonly as probe
from backtesting.multi_symbol_readiness import SYMBOLS, SERVER


def _reference_epoch(ntp, mono):
    return ntp["estimated_epoch_at_receipt"] + mono() - ntp["mono_at_receipt"]


def btc_schedule_context(utc_epoch, offset=None):
    """Compare with published regular hours, not with broker holiday status."""
    options = (offset,) if offset is not None else (2, 3)
    status = {}
    for option in options:
        local = datetime.fromtimestamp(utc_epoch, probe.UTC) + timedelta(hours=option)
        minute = local.hour * 60 + local.minute
        start = 45 if local.weekday() == 5 else 5
        end = 23 * 60 + (55 if local.weekday() == 4 else 59)
        status[str(option)] = start <= minute < end
    return {"published_schedule_within_by_offset": status,
            "exchange_session_confirmed": False}


def capture_missing_quotes(api, symbol, ntp, *, mono=time.monotonic, wall=time.time, sleep=time.sleep):
    samples, first, last = [], None, None
    counters = {"none": 0, "repeated": 0, "advances": 0, "backwards": 0,
                "invalid": 0, "exceptions": 0}
    errors = set()
    deadline = mono() + 6
    while mono() < deadline and len(samples) < 3:
        try:
            tick = api.symbol_info_tick(symbol)
        except Exception:
            counters["exceptions"] += 1
            errors.add(probe._error_code(api))
        else:
            if tick is None:
                counters["none"] += 1
                errors.add(probe._error_code(api))
            else:
                try:
                    sample = probe.observed_tick(tick, _reference_epoch(ntp, mono), wall())
                except (ValueError, OverflowError):
                    counters["invalid"] += 1
                else:
                    if last is None:
                        first = sample
                    else:
                        change = sample["original"]["time_msc"] - last["original"]["time_msc"]
                        if change < 0:
                            counters["backwards"] += 1
                        elif change == 0:
                            counters["repeated"] += 1
                        else:
                            counters["advances"] += 1
                            samples.append(sample)
                    last = sample
        if counters["backwards"] or len(samples) == 3:
            break
        sleep(0.1)
    offsets = {row["offset_candidate_hours"] for row in samples}
    if counters["backwards"]:
        status = "epoch_reversed"
    elif last is None:
        status = "api_error_or_quote_absent" if counters["none"] or counters["exceptions"] else "quote_invalid"
    elif counters["advances"] < 2:
        status = "insufficient_advances"
    elif len(offsets) != 1 or None in offsets:
        status = "timestamp_or_recency_unresolved"
    else:
        status = "advancing_and_offset_observed"
    possible_age_by_offset = None if last is None else {
        key: -value for key, value in last["tick_minus_observation_seconds_by_offset"].items()
    }
    return {"status": status, "counters": counters, "last_error_codes_for_misses": sorted(e for e in errors if e is not None),
            "miss_error_may_be_stale": True, "first": first, "last": last, "samples": samples,
            "possible_age_by_offset_seconds": possible_age_by_offset}


def latest_m15_cutoff(sample):
    observed = datetime.fromisoformat(sample["observation_utc_independent"].replace("Z", "+00:00"))
    current = observed.replace(minute=observed.minute // 15 * 15, second=0, microsecond=0)
    return current - timedelta(minutes=15)


def closed_m15_window(rates, sample):
    import pandas as pd
    from config import CANDLES
    from backtesting.historical_time_normalization import TRANSITION_DATES_2026
    from backtesting.market_data import normalize_rates

    frame = pd.DataFrame(rates)
    if len(frame) != CANDLES or "time" not in frame:
        raise ValueError("incomplete_M15_rate_window")
    raw = pd.to_datetime(frame.pop("time"), unit="s", utc=True)
    offset = sample["offset_candidate_hours"]
    if offset is None or raw.isna().any() or not raw.is_monotonic_increasing:
        raise ValueError("M15_clock_unresolved")
    if offset and (
        not raw.dt.year.eq(2026).all()
        or any(raw.iloc[0].date() <= day <= raw.iloc[-1].date() for day in TRANSITION_DATES_2026)
    ):
        raise ValueError("M15_study_window_crosses_unverified_seasonal_boundary")
    frame["time_utc"] = raw - pd.Timedelta(hours=offset)
    bars = normalize_rates(frame)
    latest_closed = latest_m15_cutoff(sample)
    if bars.index[-1] != latest_closed + timedelta(minutes=15) or bars.index[-2] != latest_closed:
        raise ValueError("latest_closed_M15_bar_unverified")
    return bars, {"latest_closed_utc": bars.index[-2].isoformat(),
                  "latest_closed_raw_epoch_s": int(raw.iloc[-2].timestamp()),
                  "offset_hours_observed": offset}


def latest_m15_candidate(rates, symbol, sample):
    from indicators import add_indicators
    from strategy import generate_signal

    bars, clock = closed_m15_window(rates, sample)
    return generate_signal(add_indicators(bars), symbol), clock


def value_current_signal(api, symbol, info, sample, account, signal, *,
                         entry_points=5, stop_points=5, adverse_key="illustrative_5_plus_5_points"):
    from config import MAX_SPREAD, RISK_PER_TRADE_PCT
    from backtesting.engine import validate_stops
    from backtesting.task58_readiness import adverse_prices, quote_spec

    spec = quote_spec(symbol, info)
    tick = sample["original"]
    side, bid, ask = signal["signal"], tick["bid"], tick["ask"]
    if sample["spread_price"] > MAX_SPREAD[symbol]:
        raise ValueError("spread_filter")
    sl, tp = validate_stops(side, bid, ask, signal["sl"], signal["tp"], spec)
    entry = ask if side == "BUY" else bid
    action = api.ORDER_TYPE_BUY if side == "BUY" else api.ORDER_TYPE_SELL
    adverse_entry, adverse_sl = adverse_prices(side, entry, sl, spec, entry_points, stop_points)
    cases = {}
    budget = account.equity * RISK_PER_TRADE_PCT / 100
    for name, prices in (("nominal", (entry, sl)), (adverse_key, (adverse_entry, adverse_sl))):
        fill, exit_ = prices
        loss = api.order_calc_profit(action, symbol, spec.volume_min, fill, exit_)
        loss_error = None if loss is not None else probe._error_code(api)
        margin = api.order_calc_margin(action, symbol, spec.volume_min, fill)
        margin_error = None if margin is not None else probe._error_code(api)
        price_loss = -loss if probe._number(loss) and loss < 0 else None
        required_margin = margin if probe._number(margin) and margin >= 0 else None
        cases[name] = {"entry": fill, "stop": exit_, "loss_usd": price_loss, "margin_usd": required_margin,
                       "gross_over_budget": None if price_loss is None else price_loss > budget,
                       "margin_over_free": None if required_margin is None else required_margin > account.margin_free,
                       "profit_error": loss_error, "margin_error": margin_error}
    return {"volume_min": spec.volume_min, "stop_rounded": sl, "tp_rounded": tp, "cases": cases,
            "budget_reference_usd": budget, "observed_margin_free_usd": account.margin_free,
            "all_in_status": "blocked_pending_verified_fees_slippage_and_swap"}


def check_symbol(api, cfg, symbol, ntp, previous, report):
    from config import CANDLES
    from backtesting.task58_readiness import OBSERVATION

    checked = datetime.fromisoformat(previous["specification_observed_utc"])
    current_utc = datetime.fromtimestamp(_reference_epoch(ntp, time.monotonic), probe.UTC)
    age = (current_utc - checked).total_seconds()
    if symbol == "BTCUSD" or not 0 <= age <= 86400:
        info = api.symbol_info(symbol)
        if info is None or getattr(info, "name", None) != symbol:
            report.update(status="symbol_unavailable_or_api_error", error=probe._error_code(api))
            return
        specs = probe._fields(info, probe.SPEC_FIELDS)
        report.update(specification=specs, specification_source="current_MT5_snapshot")
    else:
        specs = previous["specification"]
        report.update(specification_source=str(OBSERVATION / f"{symbol}.json"), previous_snapshot_age_seconds=age)
    if symbol == "BTCUSD":
        report["published_schedule_context"] = btc_schedule_context(current_utc.timestamp())
        if specs.get("select") is False:
            report["status"] = "available_but_not_selected"
            return
        if specs.get("select") is not True:
            report["status"] = "selection_unverified"
            return
    else:
        report["historical_comparison"] = "Task57_evidence_retained"
    captured = capture_missing_quotes(api, symbol, ntp)
    report["quotes"] = captured
    if captured["status"] != "advancing_and_offset_observed":
        report["status"] = captured["status"]
        return
    sample = captured["samples"][-1]
    if symbol == "BTCUSD":
        # Only BTCUSD lacked the bounded timestamp/Bid/Ask comparison.
        offset = sample["offset_candidate_hours"]
        quote = sample["original"]
        volume = specs["volume_min"]
        report["nominal_minimum_margin"] = {}
        for direction, action, price in (
            ("BUY", api.ORDER_TYPE_BUY, quote["ask"]), ("SELL", api.ORDER_TYPE_SELL, quote["bid"]),
        ):
            probe.guarded_account(api, cfg)
            margin = api.order_calc_margin(action, symbol, volume, price)
            report["nominal_minimum_margin"][direction] = {
                "volume": volume, "price": price,
                "margin_usd": margin if probe._number(margin) and margin >= 0 else None,
                "error": probe._error_code(api) if margin is None else None,
            }
        raw = datetime.fromtimestamp(sample["original"]["time_msc"] / 1000, probe.UTC)
        windows = {"raw_epoch": raw}
        if offset:
            windows["calibrated"] = raw - timedelta(hours=offset)
        report["historical_windows"] = {}
        for label, center in windows.items():
            probe.guarded_account(api, cfg)
            try:
                report["historical_windows"][label] = probe.query_window(
                    api, symbol, [center], [sample], specs["point"],
                )
            except Exception as exc:
                report["historical_windows"][label] = {"status": "query_failed",
                    "error_type": type(exc).__name__, "error_code": probe._error_code(api)}
        raw_result = report["historical_windows"]["raw_epoch"]
        report["historical_evidence"] = (
            "matched_live_epoch_and_flags" if any(
                m["flags_match"] and m["same_epoch_count"] == 1 for m in raw_result.get("matches", [])
            ) else "insufficient_or_unsynchronized_coverage"
        )
    probe.guarded_account(api, cfg)
    rates = api.copy_rates_from_pos(symbol, api.TIMEFRAME_M15, 0, CANDLES)
    if rates is None:
        report.update(status="M15_query_failed", error=probe._error_code(api))
        return
    signal, clock = latest_m15_candidate(rates, symbol, sample)
    report["M15"] = clock
    if signal is None:
        report["status"] = "no_current_strategy_signal"
        return
    report["strategy_signal"] = signal
    account, _ = probe.guarded_account(api, cfg)
    recent_tick = api.symbol_info_tick(symbol)
    if recent_tick is None:
        report.update(status="quote_unavailable_at_valuation", error=probe._error_code(api))
        return
    recent_sample = probe.observed_tick(recent_tick, _reference_epoch(ntp, time.monotonic), time.time())
    if (
        recent_sample["offset_candidate_hours"] != sample["offset_candidate_hours"]
        or recent_sample["original"]["time_msc"] < sample["original"]["time_msc"]
        or clock["latest_closed_utc"] != latest_m15_cutoff(recent_sample).isoformat()
    ):
        report["status"] = "quote_or_M15_boundary_changed_at_valuation"
        return
    report["valuation_quote"] = recent_sample
    report["minimum_lot_price_only"] = value_current_signal(api, symbol, specs, recent_sample, account, signal)
    report["status"] = "strategy_stop_priced_costs_pending"


def collect_missing(api, cfg, output, *, ntp_query):
    from backtesting.task58_readiness import OBSERVATION

    def save(name, obj):
        data = json.dumps(obj, indent=2, allow_nan=False).encode("utf-8")
        if len(data) > probe.MAX_FILE_BYTES:
            raise ValueError("report_file_cap_exceeded")
        with (output / name).open("xb") as stream:
            stream.write(data)

    summary = {"task": 58, "server": SERVER, "status": "blocked",
               "symbols": dict.fromkeys(SYMBOLS, "not_attempted"), "orders_sent": False}
    try:
        account, _ = probe.guarded_account(api, cfg)
        summary["account_at_start"] = probe._account_snapshot(account)
        ntp = ntp_query()
        if not 0 <= ntp["round_trip_seconds"] <= 2 or abs(ntp["system_minus_independent_seconds"]) > 5:
            raise ValueError("independent_utc_reference_outside_tolerance")
        summary["utc_reference"] = {name: ntp[name] for name in ("source", "estimated_utc_at_receipt",
                                                                  "system_minus_independent_seconds", "round_trip_seconds")}
        for symbol in SYMBOLS:
            probe.guarded_account(api, cfg)
            probe._connection_stage(output, "task58_symbol_started", symbol=symbol)
            report = {"symbol": symbol, "server": SERVER}
            try:
                previous = json.loads((OBSERVATION / f"{symbol}.json").read_text(encoding="utf-8"))
                check_symbol(api, cfg, symbol, ntp, previous, report)
            except probe.IdentityBlocked:
                raise
            except Exception as exc:
                report.update(status="symbol_error", error_type=type(exc).__name__)
                if isinstance(exc, ValueError):
                    report["reason"] = str(exc)[:180]
            probe.guarded_account(api, cfg)
            save(f"{symbol}.json", report)
            summary["symbols"][symbol] = report["status"]
            probe._connection_stage(output, "task58_symbol_finished", symbol=symbol, status=report["status"])
        summary["status"] = "finished_with_per_symbol_results"
    except Exception as exc:
        summary["failure_type"] = type(exc).__name__
        if isinstance(exc, probe.IdentityBlocked):
            summary["failure_reason"] = str(exc)
    save("summary.json", summary)
    return 0 if summary["status"] == "finished_with_per_symbol_results" else 2
