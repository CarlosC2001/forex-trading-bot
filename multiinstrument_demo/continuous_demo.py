"""Launch one continuously supervised DEMO process from an approved local profile."""

import argparse
import ast
import asyncio
import hashlib
import json
import logging
import math
import os
import re
import shlex
import sqlite3
import sys
import time
from contextlib import closing
from datetime import datetime, timedelta, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path

import config
import multi_demo
from conservative_risk import estimate_costs_per_lot
from deal_history_clock import OFFSETS, measure_offsets, raw_deal_time
from demo_sessions import calendar_utc, load_dated_calendar, session_kind
from mt5_data import calibrate_live_tick_timestamp

ROOT = config.BASE_DIR.parent
SYMBOLS = tuple(config.PAIRS)
logger = logging.getLogger("continuous_demo")
STOP_FILE = config.BASE_DIR / "STOP_MULTI_DEMO"


class Blocked(RuntimeError):
    pass


def _json(path):
    with path.open(encoding="utf-8-sig") as file:
        data = json.load(file)
    if not isinstance(data, dict):
        raise Blocked("expected_json_object")
    return data


def legacy_identity(root):
    names = {"EXPECTED_ACCOUNT_LOGIN", "PREVIOUS_DEMO_ACCOUNT_LOGIN",
             "ACCOUNT_STATE_NAMESPACE", "EXPECTED_SERVER", "BOT_MAGIC"}
    values = {}
    for node in ast.parse((root / "config.py").read_text(encoding="utf-8-sig")).body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            if node.targets[0].id in names:
                values[node.targets[0].id] = ast.literal_eval(node.value)
    login = values.get("EXPECTED_ACCOUNT_LOGIN")
    if (type(login) is not int or login <= 0 or login == values.get("PREVIOUS_DEMO_ACCOUNT_LOGIN")
            or values.get("EXPECTED_SERVER") != multi_demo.SERVER
            or values.get("ACCOUNT_STATE_NAMESPACE") != config.account_state_namespace(multi_demo.SERVER, login)
            or type(values.get("BOT_MAGIC")) is not int):
        raise Blocked("legacy_demo_identity_not_verified")
    return values

ODOO_SERVICE = "odoo-server-17.0"


def _odoo_service_programs():
    import winreg

    service_key = rf"SYSTEM\CurrentControlSet\Services\{ODOO_SERVICE}"
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, service_key) as key:
        wrapper = winreg.QueryValueEx(key, "ImagePath")[0]
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, service_key + r"\Parameters") as key:
        executable = winreg.QueryValueEx(key, "Application")[0]
        arguments = winreg.QueryValueEx(key, "AppParameters")[0]
    return wrapper, executable, shlex.split(arguments, posix=False)[0]


def _installed_path(value):
    return Path(os.path.expandvars(value.strip('"'))).resolve(strict=True)


def is_verified_odoo_child(proc, name):
    import psutil
    if name != "python.exe":
        return False
    try:
        service = psutil.win_service_get(ODOO_SERVICE).as_dict()
        parent_pid = service.get("pid")
        if service.get("status") != "running" or type(parent_pid) is not int or parent_pid <= 0:
            return False
        wrapper, python, script = map(_installed_path, _odoo_service_programs())
        install = python.parent.parent
        program_files = _installed_path(os.environ["ProgramFiles"])
        if (install.parent != program_files or not re.fullmatch(r"Odoo 17\.0(?:\.\d+)?", install.name, re.I)
                or python != install / "python" / "python.exe"
                or wrapper != install / "nssm" / "win64" / "nssm.exe"
                or script != install / "server" / "odoo-bin"
                or _installed_path(service["binpath"]) != wrapper):
            return False

        parent, child = psutil.Process(parent_pid), psutil.Process(proc.pid)
        parent_start, child_start = parent.create_time(), child.create_time()
        return (0 < parent_start < child_start == proc.create_time()
                and child.ppid() == parent_pid and _installed_path(child.exe()) == python
                and _installed_path(parent.exe()) == wrapper and child.is_running() and parent.is_running()
                and psutil.Process(child.pid).create_time() == child_start
                and psutil.Process(parent_pid).create_time() == parent_start
                and psutil.win_service_get(ODOO_SERVICE).as_dict() == service)
    except (psutil.Error, OSError, AttributeError, TypeError, ValueError, IndexError, KeyError):
        return False


def legacy_manager_absent(root):
    import psutil

    for proc in psutil.process_iter(["pid", "name"]):
        try:
            name = (proc.info["name"] or "").lower()
            if proc.pid == os.getpid() or not (name.startswith("python") or name in {"py.exe", "powershell.exe", "pwsh.exe"}):
                continue
            try:
                args = proc.cmdline()
            except psutil.AccessDenied:
                if is_verified_odoo_child(proc, name):
                    continue
                raise
            if not args and (name.startswith("python") or name == "py.exe"):
                raise Blocked("cannot_exclude_another_python_manager")
            for arg in args[1:]:
                token = arg.strip('"').replace("\\", "/").lower()
                if token.rsplit("/", 1)[-1] in {
                    "demo_gbpusd_trial", "demo_gbpusd_trial.py", "run_demo_gbpusd_trial.ps1"
                }:
                    raise Blocked("legacy_gbpusd_manager_running")
                if token.rsplit("/", 1)[-1] in {"main", "main.py", "continuous_demo", "continuous_demo.py"}:
                    project = (Path(proc.cwd()) / arg.strip('"')).resolve()
                    if project.parent in {root, config.BASE_DIR} or token in {"main", "continuous_demo"}:
                        raise Blocked("another_forex_manager_running")
        except (psutil.NoSuchProcess, psutil.ZombieProcess):
            continue
        except psutil.AccessDenied as exc:
            if name.startswith("python") or name == "py.exe":
                raise Blocked(
                    "cannot_exclude_another_python_manager"
                ) from exc

def legacy_paths(root, namespace):
    def path(stem, suffix="json"):
        return root / f"{stem}.acct-{namespace}.{suffix}"

    trial = path("demo_test_state")
    risk = path("conservative_risk_state")
    timer = path("demo_time_limit", "sqlite3")
    pending = path("pending_orders")
    ownership = path("risk_data")
    return trial, Path(str(trial) + ".claimed"), timer, risk, Path(str(risk) + ".locked"), pending, ownership


def _sqlite_sidecars(path):
    return tuple(Path(str(path) + suffix) for suffix in ("-journal", "-wal", "-shm"))


def state_signature(paths):
    contents = []
    sidecars = tuple(sidecar for path in paths if path.suffix == ".sqlite3" for sidecar in _sqlite_sidecars(path))
    for path in (*paths, *sidecars):
        try:
            stamp = path.stat()
            contents.append((stamp.st_mtime_ns, stamp.st_size, hashlib.sha256(path.read_bytes()).hexdigest()))
        except FileNotFoundError:
            contents.append(None)
    return tuple(contents)


def _check_flat(api, legacy_magic, bound_ids=()):
    positions, orders = api.positions_get(), api.orders_get()
    if (positions is None or orders is None or any(
            getattr(o, "magic", None) in (None, legacy_magic) or o.magic != config.BOT_MAGIC
            or getattr(o, "position_id", None) in bound_ids for o in orders)):
        raise Blocked("pending_orders_or_exposure_unknown")
    if any(p.magic == legacy_magic or p.magic != config.BOT_MAGIC or p.ticket in bound_ids
           or getattr(p, "identifier", None) in bound_ids for p in positions):
        raise Blocked("legacy_or_external_position_open")


def _number_matches(value, expected, tolerance=1e-9):
    return (type(value) in (int, float) and type(expected) in (int, float)
            and math.isfinite(value) and math.isfinite(expected)
            and math.isclose(value, expected, rel_tol=0, abs_tol=tolerance))


def _check_closed_risk(trial, timed, ownership, risk_state, *, stale):
    ticket = trial["position_ticket"]
    if stale or risk_state:
        if (risk_state.get("status") != "fill_reconciled_within_budget"
                or risk_state.get("locked") is not False or risk_state.get("broker_send_started") is not False
                or any(risk_state.get(key) != trial.get(key) for key in (
                    "symbol", "direction", "order_ticket", "deal_ticket", "position_ticket",
                ))):
            raise Blocked("legacy_risk_fill_unreconciled")
    if not ownership:
        return
    record = ownership.get(str(ticket))
    if len(ownership) != 1 or not isinstance(record, dict):
        raise Blocked("legacy_risk_record_ticket_mismatch")
    sizing = record.get("conservative_risk")
    fill = sizing.get("post_fill") if isinstance(sizing, dict) else None
    if (not isinstance(fill, dict) or fill.get("position_ticket") != ticket
            or fill.get("status") not in {"within_budget", "partial_within_budget"}
            or fill.get("block_new_entries") is not False or fill.get("account_currency") != "USD"
            or fill != trial.get("risk_reconciliation")
            or not _number_matches(fill.get("volume"), timed["initial_volume"])
            or not _number_matches(fill.get("entry_price"), timed["entry_price"])
            or not _number_matches(fill.get("sl"), trial.get("sl_initial"))
            or not _number_matches(fill.get("tp"), trial.get("tp_initial"))
            or not _number_matches(record.get("sl_initial"), fill["sl"])
            or not _number_matches(record.get("tp_initial"), fill["tp"])
            or not _number_matches(record.get("initial_risk"), abs(fill["entry_price"] - fill["sl"]))
            or not _number_matches(record.get("initial_risk"), trial.get("initial_risk"))):
        raise Blocked("legacy_risk_record_not_attributable")


def _proof_closed(api, trial, timed, legacy_magic, ownership, risk_state, *, stale):
    identifier = timed.get("position_id")
    entry = trial.get("order_ticket")
    entry_deal = trial.get("deal_ticket")
    ticket = trial.get("position_ticket")
    direction = trial.get("direction")
    volume, entry_price = timed.get("initial_volume"), timed.get("entry_price")
    request, response = trial.get("request"), trial.get("response")
    side = api.DEAL_TYPE_BUY if direction == "BUY" else api.DEAL_TYPE_SELL
    order_type = api.ORDER_TYPE_BUY if direction == "BUY" else api.ORDER_TYPE_SELL
    if (type(identifier) is not int or identifier <= 0 or type(entry) is not int or entry <= 0
            or type(ticket) is not int or ticket <= 0 or type(entry_deal) is not int or entry_deal <= 0
            or direction not in {"BUY", "SELL"} or ticket != timed.get("ticket")
            or timed.get("order") != entry or timed.get("symbol") != "GBPUSD"
            or timed.get("direction") != direction or timed.get("namespace") != config.ACCOUNT_STATE_NAMESPACE
            or trial.get("time_limit_namespace") != timed.get("namespace") or trial.get("attempt") != 1
            or not _number_matches(volume, volume) or volume <= 0
            or not _number_matches(entry_price, entry_price) or entry_price <= 0
            or not isinstance(request, dict) or request.get("symbol") != "GBPUSD"
            or request.get("magic") != legacy_magic or request.get("type") != order_type
            or request.get("action") != api.TRADE_ACTION_DEAL
            or not _number_matches(request.get("volume"), request.get("volume")) or volume > request["volume"] + 1e-9
            or not isinstance(response, dict) or response.get("order") != entry or response.get("deal") != entry_deal
            or response.get("retcode") not in (api.TRADE_RETCODE_DONE, api.TRADE_RETCODE_DONE_PARTIAL)
            or not _number_matches(response.get("volume"), volume)
            or not _number_matches(response.get("price"), entry_price)):
        raise Blocked("legacy_opening_identity_incomplete")
    if stale and (
            trial.get("protection_confirmed") is not True or trial.get("emergency_close_attempted") is not False
            or timed.get("submission_started") is not False
            or any(timed.get(key) for key in ("sent_request", "broker_response", "exit_deal_details"))):
        raise Blocked("legacy_close_request_uncertain")
    if type(timed.get("submission_started")) is not bool:
        raise Blocked("legacy_close_request_uncertain")
    if (trial.get("confirmed_fill_utc") != timed.get("fill_utc")
            or trial.get("claimed_at_utc") != timed.get("claim_utc")):
        raise Blocked("legacy_persisted_fill_clock_mismatch")
    _check_closed_risk(trial, timed, ownership, risk_state, stale=stale)
    _check_flat(api, legacy_magic, (ticket, identifier))
    deals = api.history_deals_get(position=identifier)
    try:
        opening, exits = multi_demo._opening_deals(api, deals, identifier, "GBPUSD", entry, side,
                                                   legacy_magic, allow_exit=True)
    except (ValueError, AttributeError, TypeError) as exc:
        raise Blocked("legacy_deal_history_unreconciled") from exc
    actual_ids = {d.ticket for d in opening}
    saved_ids = timed.get("opening_deals")
    if (not isinstance(saved_ids, list) or entry_deal not in actual_ids or len(saved_ids) != len(actual_ids)
            or set(saved_ids) != actual_ids or not _number_matches(sum(d.volume for d in opening), volume)
            or not _number_matches(sum(d.price * d.volume for d in opening) / volume, entry_price)):
        raise Blocked("legacy_opening_deals_mismatch")
    if not exits or not _number_matches(sum(d.volume for d in exits), volume):
        raise Blocked("legacy_exit_volume_unreconciled")
    if timed["submission_started"]:
        saved_exits = timed.get("exit_deal_details")
        if (not isinstance(saved_exits, list) or not all(isinstance(row, dict) for row in saved_exits)
                or {row.get("ticket") for row in saved_exits} != {d.ticket for d in exits}
                or len(saved_exits) != len(exits)):
            raise Blocked("legacy_prior_close_request_unreconciled")
    if any(d.time_msc <= 0 for d in opening + exits) or min(d.time_msc for d in exits) < max(d.time_msc for d in opening):
        raise Blocked("legacy_exit_time_unreconciled")
    manual_reasons = {api.DEAL_REASON_CLIENT, api.DEAL_REASON_MOBILE, api.DEAL_REASON_WEB}
    exit_reasons = {d.reason for d in exits}
    if stale and not exit_reasons <= manual_reasons | {api.DEAL_REASON_SL, api.DEAL_REASON_TP}:
        raise Blocked("legacy_exit_reason_unreconciled")
    cash = {key: sum(getattr(d, key) for d in deals) for key in ("profit", "commission", "swap", "fee")}
    exit_price = sum(d.volume * d.price for d in exits) / volume
    if not all(math.isfinite(value) for value in (*cash.values(), exit_price)) or exit_price <= 0:
        raise Blocked("legacy_exit_values_invalid")
    _check_flat(api, legacy_magic, (ticket, identifier))
    status = "manual_close_reconciled" if exit_reasons <= manual_reasons else "closed_reconciled"
    return status, (len(opening), len(exits), volume, entry_price, exit_price, cash, sum(cash.values())), (opening, exits)


def verify_handover(api, paths, legacy_magic, now, *, captured_deals=None):
    """Read old state without importing or running the old order manager."""
    trial_path, claim, timer, risk, latch, pending, ownership = paths
    multi_demo.identity(api)
    before = state_signature(paths)
    _check_flat(api, legacy_magic)
    if pending.is_file() and _json(pending):
        raise Blocked("legacy_pending_order_unreconciled")
    saved_risk = _json(ownership) if ownership.is_file() else {}
    risk_state = _json(risk) if risk.is_file() else {}
    proof = None
    timer_events, audit = [], []
    timed = {}
    if timer.is_file():
        # The legacy controller uses SQLite's rollback journal. A sidecar
        # can indicate an interrupted or concurrent transaction.
        if any(sidecar.exists() for sidecar in _sqlite_sidecars(timer)):
            raise Blocked("legacy_timer_transaction_unreconciled")
        with closing(sqlite3.connect(timer.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
            row = db.execute("SELECT payload FROM trial WHERE id=1").fetchone()
            if row:
                if captured_deals is not None:
                    audit = db.execute("SELECT utc, event FROM audit ORDER BY rowid").fetchall()
                    timer_events = [event for _, event in audit]
                else:
                    timer_events = [event for event, in db.execute("SELECT event FROM audit ORDER BY rowid")]
            timed = json.loads(row[0]) if row else {}
            if not isinstance(timed, dict):
                raise Blocked("legacy_timed_state_invalid")
    if not trial_path.is_file():
        if (claim.exists() or timed or saved_risk or latch.exists()
                or risk_state.get("locked") or risk_state.get("broker_send_started")):
            raise Blocked("legacy_attempt_missing_or_uncertain")
        # A fresh handover with no state still checks for recent unlogged fills.
        # Pad the window for the supported server offsets. A legacy match here
        # requires reconciliation, regardless of its precise UTC placement.
        recent = api.history_deals_get(now - timedelta(hours=51), now + timedelta(hours=3))
        if recent is None or any(d.symbol == "GBPUSD" and d.magic == legacy_magic for d in recent):
            raise Blocked("legacy_history_unavailable_or_fill_without_state")
        result = "no_legacy_attempt"
    else:
        trial = _json(trial_path)
        if not claim.is_file() or trial.get("symbol") != "GBPUSD":
            raise Blocked("legacy_attempt_without_claim_or_symbol")
        status = trial.get("status")
        states = status, timed.get("status")
        if states in {("closed", "closed"), ("filled_protected", "tracking"), ("partial_protected", "tracking")}:
            stale = states != ("closed", "closed")
            if latch.exists() and not risk_state:
                raise Blocked("legacy_latch_without_risk_evidence")
            if stale and (latch.exists() or timer_events[-1:] != ["tracking"]
                          or not timer_events[:-1] or set(timer_events[:-1]) != {"entry_time_checks_passed"}):
                raise Blocked("legacy_close_audit_unreconciled")
            result, proof, deals = _proof_closed(api, trial, timed, legacy_magic, saved_risk, risk_state,
                                                 stale=stale)
        elif status == "rejected" and trial.get("reconciled") is True and not timed and not trial.get("position_ticket"):
            if saved_risk or latch.exists() or risk_state.get("locked") or risk_state.get("broker_send_started"):
                raise Blocked("legacy_rejection_risk_state_unreconciled")
            response = trial.get("response") or {}
            from order_manager import _DEFINITE_REJECTIONS
            if response.get("retcode") not in _DEFINITE_REJECTIONS or response.get("deal"):
                raise Blocked("legacy_rejection_unproven")
            if response.get("order"):
                deals = api.history_deals_get(ticket=response["order"])
                if deals is None or deals:
                    raise Blocked("legacy_rejection_history_unreconciled")
            result = "rejection_reconciled"
        else:
            raise Blocked("legacy_attempt_or_close_unreconciled")
    multi_demo.identity(api)
    if before != state_signature(paths):
        raise Blocked("legacy_state_changed_during_handover")
    if proof:
        logger.info("GBPUSD conciliado. Deals entrada=%d salida=%d volumen=%.2f entrada=%.5f salida=%.5f "
                    "importes=%s neto=%.2f USD", *proof)
        if captured_deals is not None:
            captured_deals.update(trial=trial, timed=timed, audit=audit, opening=deals[0], exits=deals[1])
    return result, before


def probe_history_clock(api, capture, clock):
    """Use the legacy NTP/send bracket and the existing matched opening."""
    if not capture:
        raise Blocked("no hay una apertura GBPUSD conciliada para medir el reloj")
    trial, timer = capture["trial"], capture["timed"]
    reference = trial["time_limit_deal_clock"]["utc_reference"]
    reference_utc = calendar_utc(reference["estimated_utc_at_receipt"])
    claim = calendar_utc(trial["claimed_at_utc"])
    if (not reference["source"].startswith("NTP:") or not 0 <= reference["round_trip_seconds"] <= 0.5
            or not timedelta(0) <= claim - reference_utc <= timedelta(hours=24)):
        raise Blocked("la referencia UTC archivada de GBPUSD no es verificable")
    checks = [calendar_utc(t) for t, event in capture["audit"] if event == "entry_time_checks_passed"]
    tracks = [calendar_utc(t) for t, event in capture["audit"] if event == "tracking"]
    before = max((t for t in checks if reference_utc <= t <= claim), default=None)
    after = min((t for t in tracks if t >= claim), default=None)
    if before is None or after is None:
        raise Blocked("faltan límites UTC archivados para la apertura GBPUSD")
    first = min(capture["opening"], key=raw_deal_time)
    stored = [row for row in timer["opening_deal_details"] if row["ticket"] == first.ticket]
    if len(stored) != 1 or (stored[0]["time"], stored[0]["time_msc"]) != (first.time, first.time_msc):
        raise Blocked("el epoch de apertura no coincide con la auditoría archivada")
    result = measure_offsets(api, first, before - timedelta(seconds=1),
                             after + timedelta(seconds=1), read_clock=clock)
    if (calendar_utc(result["opening_utc"]) != calendar_utc(timer["fill_utc"])
            or result["deal_offset_hours"] != timer.get("deal_offset_hours")):
        raise Blocked("el offset medido contradice la apertura conciliada")
    now = clock()
    fill = calendar_utc(timer["fill_utc"])
    exits = []
    for row in capture["exits"]:
        raw = raw_deal_time(row)
        candidates = {str(h): (raw - timedelta(hours=h)).isoformat() for h in OFFSETS
                      if fill <= raw - timedelta(hours=h) <= now}
        if not candidates:
            raise Blocked("epoch de salida incompatible con la apertura y el UTC observado")
        exits.append({"time": row.time, "time_msc": row.time_msc, "utc_candidates": candidates})
    result.update({"status": "offsets_observed_for_opening", "as_of_utc": now.isoformat(),
                   "archive_utc_reference": reference, "opening_bracket_utc": [before.isoformat(), after.isoformat()],
                   "closure": exits, "observation_only": True})
    return result


class Clock:
    def __init__(self, query, *, wall=time.time, monotonic=time.monotonic):
        self.query, self.wall, self.monotonic = query, wall, monotonic
        self.epoch, self.anchor, self.last_attempt = None, None, float("-inf")

    def __call__(self):
        current = self.monotonic()
        if (self.anchor is None or current - self.anchor >= 300) and current - self.last_attempt >= 30:
            self.last_attempt = current
            try:
                ref = self.query()
                epoch = float(ref["estimated_epoch_at_receipt"])
                anchor = float(ref["mono_at_receipt"])
                if (not math.isfinite(epoch) or not 0 <= self.monotonic() - anchor <= 3
                        or not 0 <= ref["round_trip_seconds"] <= 0.5):
                    raise ValueError("reference_quality")
                self.epoch, self.anchor = epoch, anchor
            except (OSError, ValueError, KeyError, TypeError):
                self.epoch, self.anchor = None, None
        if self.anchor is None:
            raise Blocked("independent_utc_unavailable")
        elapsed = self.monotonic() - self.anchor
        if not 0 <= elapsed < 300 or abs(self.wall() - (self.epoch + elapsed)) > 0.75:
            raise Blocked("independent_utc_expired_or_divergent")
        return datetime.fromtimestamp(self.epoch + elapsed, timezone.utc)


def profile(path, namespace):
    data = _json(path)
    symbols = data.get("symbols")
    if (type(data.get("version")) is not int or data["version"] != 1
            or data.get("server") != multi_demo.SERVER or data.get("account_plan") != "Standard/USD"
            or data.get("authorized_namespace") != namespace
            or not isinstance(symbols, dict) or set(symbols) != set(SYMBOLS)):
        raise Blocked("demo_profile_identity_or_schema_invalid")
    for settings in symbols.values():
        if (not isinstance(settings, dict) or type(settings.get("analyze")) is not bool
                or type(settings.get("entries")) is not bool or settings.get("duration_hours") is not None):
            raise Blocked("per_symbol_scope_or_duration_invalid")
    return data


def _scope(data):
    return tuple((s, data["symbols"][s]["analyze"], data["symbols"][s]["entries"]) for s in SYMBOLS)


def apply_evidence(data):
    settings = data["symbols"]
    for name, key in (("CONSERVATIVE_RISK_EXECUTION_COSTS", "costs"),
                      ("CONSERVATIVE_RISK_ENTRY_SLIPPAGE_POINTS", "entry_slippage_points"),
                      ("CONSERVATIVE_RISK_STOP_SLIPPAGE_POINTS", "stop_slippage_points")):
        values = getattr(config, name)
        values.clear()
        values.update({s: settings[s][key] for s in SYMBOLS if settings[s].get(key) is not None})
    config.MULTI_DEMO_SYMBOLS.clear()
    config.MULTI_DEMO_SYMBOLS.update(settings)
    config.MULTI_DEMO_DEAL_CLOCK = data.get("deal_clock")


def configure(load_identity, data, clock, gate):
    names = {"TRADING_MODE": "demo", "ENABLE_MULTI_DEMO": True, "ENABLE_CONSERVATIVE_RISK": True,
             "BOT_MAGIC": 123467, "MULTI_DEMO_AUTHORIZED_NAMESPACE": load_identity["ACCOUNT_STATE_NAMESPACE"],
             "MULTI_DEMO_CLOCK": clock, "MULTI_DEMO_ENTRY_GATE": gate, **{
                 key: value for key, value in load_identity.items() if key != "BOT_MAGIC"
             }}
    for key, value in names.items():
        setattr(config, key, value)
    for setting, filename in config.STATE_FILENAMES.items():
        setattr(config, setting, config._account_state_path(filename))
    apply_evidence(data)


def symbol_status(api, symbol, settings, now, account):
    if not settings["analyze"]:
        return "analisis_desactivado"
    if not settings["entries"]:
        return "solo_analisis"
    try:
        info, tick = api.symbol_info(symbol), api.symbol_info_tick(symbol)
        quote = calibrate_live_tick_timestamp(tick, now, symbol, multi_demo.SERVER)
        if (info is None or not info.visible or not info.select or info.order_mode & 49 != 49
                or info.trade_mode not in {api.SYMBOL_TRADE_MODE_FULL, api.SYMBOL_TRADE_MODE_SHORTONLY,
                                           api.SYMBOL_TRADE_MODE_LONGONLY}
                or not info.filling_mode & 3 or info.volume_min <= 0 or info.volume_step <= 0):
            return "contrato_o_permisos_no_verificados"
        calendar = load_dated_calendar(settings.get("calendar"), now, server=multi_demo.SERVER, symbol=symbol)
        if session_kind(calendar, now) != "open":
            return "mercado_cerrado"
        if (not quote or not -1 <= quote["age_seconds"] <= 5
                or tick.ask - tick.bid > config.MAX_SPREAD[symbol]):
            return "tick_o_spread_no_utilizable"
        for name in ("entry_slippage_points", "stop_slippage_points"):
            if not math.isfinite(settings[name]) or settings[name] < 0:
                return "deslizamiento_no_configurado"
        costs = settings["costs"]
        multi_demo.market_plan(api, settings, symbol, info, tick, now, costs)
        margins = []
        for side, action, price in (
            ("BUY", api.ORDER_TYPE_BUY, tick.ask), ("SELL", api.ORDER_TYPE_SELL, tick.bid),
        ):
            estimate_costs_per_lot(costs, "USD", side)
            margins.append(api.order_calc_margin(action, symbol, info.volume_min, price))
        if not any(m is not None and math.isfinite(m) and 0 < m <= account.margin_free for m in margins):
            return "margen_minimo_insuficiente"
        return "preflight_ok_riesgo_pendiente_de_senal"
    except (OSError, ValueError, AttributeError, KeyError, TypeError, OverflowError) as exc:
        return f"datos_o_costes_insuficientes ({exc})"


def launch(args, *, api, clock, require_running, check_processes=legacy_manager_absent):
    probe_only = getattr(args, "probe_deal_clock", False)
    if probe_only and args.activate_demo:
        raise Blocked("el diagnóstico de deals es incompatible con la activación")
    identity = legacy_identity(ROOT)
    data = profile(args.profile, identity["ACCOUNT_STATE_NAMESPACE"])
    paths = legacy_paths(ROOT, identity["ACCOUNT_STATE_NAMESPACE"])
    attested = None

    applied_signature = state_signature((args.profile,))

    def gate(*, entry=True, refresh=False):
        nonlocal applied_signature
        require_running()
        check_processes(ROOT)
        if attested is None or state_signature(paths) != attested:
            raise Blocked("transicion_heredada_no_verificada_o_modificada")
        if entry:
            if STOP_FILE.exists():
                raise Blocked("parada_controlada_solicitada")
            current = state_signature((args.profile,))
            if refresh and current != applied_signature:
                refreshed = profile(args.profile, identity["ACCOUNT_STATE_NAMESPACE"])
                if _scope(refreshed) != _scope(data):
                    raise Blocked("cambio_de_alcance_exige_nuevo_preflight")
                if state_signature((args.profile,)) != current:
                    raise Blocked("perfil_en_actualizacion")
                apply_evidence(refreshed)
                applied_signature = current
            elif current != applied_signature:
                raise Blocked("evidencia_cambio_durante_la_validacion")

    configure(identity, data, clock, gate)
    check_processes(ROOT)
    require_running()
    if not api.initialize(path=args.terminal_path, timeout=10_000):
        raise Blocked("terminal_ipc_unavailable")
    try:
        require_running()
        import order_manager
        # Import after configuring the isolated filenames and flags.
        order_manager.trading_authorized()
        account, _ = multi_demo.identity(api)
        now = clock()
        if not all(math.isfinite(v) for v in (account.equity, account.margin_free)) or account.equity <= 0:
            raise Blocked("valoracion_de_cuenta_indisponible")
        captured = {} if probe_only else None
        outcome, attested = verify_handover(api, paths, identity["BOT_MAGIC"], now, captured_deals=captured)
        require_running()
        check_processes(ROOT)
        logger.info("Transición de GBPUSD %s", outcome)
        if probe_only:
            result = probe_history_clock(api, captured, clock)
            require_running()
            multi_demo.identity(api)
            if state_signature(paths) != attested:
                raise Blocked("el estado anterior cambió durante el diagnóstico de deals")
            logger.info("Diagnóstico de deals de solo lectura %s", json.dumps(result, ensure_ascii=False))
            return
        positions = api.positions_get()
        if positions is None or any(not order_manager.verified_multi_position(p) for p in positions):
            raise Blocked("exposicion_multiinstrumento_no_atribuida")
        closing_pending = order_manager.multi_unreconciled_closes(positions)
        recovery_required = (multi_demo.unresolved_on_disk() or bool(order_manager.get_pending_orders())
                             or order_manager.conservative_risk_locked() or closing_pending)
        if recovery_required:
            logger.warning("Estado multiinstrumento pendiente. Las entradas quedan bloqueadas mientras se concilia.")
        clock_proved = True
        try:
            multi_demo.deal_clock(now.replace(hour=0, minute=0, second=0, microsecond=0), now, checked_at=now)
        except ValueError as exc:
            clock_proved = False
            logger.warning("Entradas bloqueadas por el reloj del historial %s", exc)
        for symbol in SYMBOLS:
            status = symbol_status(api, symbol, data["symbols"][symbol], now, account)
            logger.info("%s %s%s", symbol, status,
                        " (bloqueo global)" if recovery_required or not clock_proved or STOP_FILE.exists() else "")
        if not args.activate_demo:
            logger.info("Preflight de solo lectura. Activación desactivada.")
            return
        if not any(a and e for _, a, e in _scope(data)) and not (positions or closing_pending):
            raise Blocked("perfil_sin_entradas_aprobadas")
        if not clock_proved and not (positions or recovery_required):
            raise Blocked("el reloj del historial impide iniciar un gestor sin posiciones que recuperar")
        gate(entry=False)
        if STOP_FILE.exists() and not (positions or recovery_required):
            raise Blocked("parada_controlada_vigente")
        import main

        def reconnect():
            require_running()
            terminal = api.terminal_info()
            if terminal is None or not terminal.connected:
                if not api.initialize(path=args.terminal_path, timeout=10_000):
                    raise Blocked("terminal_ipc_unavailable")
            require_running()

        main.connect_mt5 = reconnect
        asyncio.run(main.run(stop_requested=STOP_FILE.exists))
    finally:
        api.shutdown()


def cli():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", required=True, type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--activate-demo", action="store_true")
    mode.add_argument("--probe-deal-clock", action="store_true")
    parser.add_argument("--pid", required=True, type=int)
    parser.add_argument("--started", required=True, type=int)
    parser.add_argument("--terminal-path", required=True)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                        handlers=[logging.StreamHandler(), RotatingFileHandler(
                            config.BASE_DIR / "multi_demo.log", maxBytes=5_000_000,
                            backupCount=3, encoding="utf-8",
                        )])
    if (config.TRADING_MODE, config.ALLOW_REAL_TRADING, config.ENABLE_MULTI_DEMO,
            config.ENABLE_CONSERVATIVE_RISK, config.ENABLE_DEMO_TIME_LIMIT) != (
                "signals", False, False, False, False):
        logger.error("La configuración base debe permanecer en signals con todas las banderas desactivadas")
        return 2
    sys.path.append(str(ROOT))
    from backtesting.diagnostics.mt5_existing_terminal import guarded_terminal
    from backtesting.diagnostics.tarea50_tick_compare import query_independent_utc
    import MetaTrader5 as mt5
    try:
        with guarded_terminal(args.pid, args.terminal_path, args.started) as require_running:
            launch(args, api=mt5, clock=Clock(query_independent_utc), require_running=require_running)
    except (OSError, RuntimeError, ValueError, sqlite3.Error, AttributeError, KeyError, TypeError) as exc:
        logger.error("Arranque bloqueado %s", exc)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(cli())

