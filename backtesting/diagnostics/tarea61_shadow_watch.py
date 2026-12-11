"""Bounded observation of future M15 closes using the existing shadow evaluator."""

import json
import sqlite3
import time
from collections import Counter
from contextlib import closing
from datetime import datetime

from backtesting.diagnostics import tarea54_readonly as probe
from backtesting.diagnostics import tarea60_shadow_readonly as shadow
from backtesting.diagnostics.mt5_existing_terminal import TerminalChanged
from backtesting.diagnostics.tarea50_tick_compare import NTP_HOST, NTP_TIMEOUT_SECONDS
from backtesting.diagnostics.tarea58_missing_readonly import _reference_epoch
from backtesting.engine import BacktestError
from backtesting.multi_symbol_readiness import load_registry


M15_SECONDS = 15 * 60
SETTLE_SECONDS = 3
DETECTION_WINDOW_SECONDS = 45
MAX_WATCH_MINUTES = 240
MAX_EVENT_BYTES = 3 * 1024 * 1024
REFERENCE_RECEIPT_MAX_SECONDS = 3
REFERENCE_USE_MAX_SECONDS = 45
NTP_RETRY_DELAY_SECONDS = 1


def next_m15_close(epoch):
    return (int(epoch) // M15_SECONDS + 1) * M15_SECONDS


def append_event(path, item):
    line = (json.dumps(item, allow_nan=False, ensure_ascii=False) + "\n").encode("utf-8")
    length = path.stat().st_size if path.exists() else 0
    if length + len(line) > MAX_EVENT_BYTES:
        raise ValueError("shadow_event_log_limit")
    with path.open("ab") as stream:
        stream.write(line)


def fresh_reference(ntp_query, monotonic):
    ref = shadow.read_reference(ntp_query)
    if not 0 <= monotonic() - ref["mono_at_receipt"] <= REFERENCE_RECEIPT_MAX_SECONDS:
        raise ValueError("ntp_receipt_stale_or_in_future")
    return ref


def window_reference(ntp_query, log, target, deadline, stop_reason, monotonic, sleep):
    attempts = []
    for number in (1, 2):
        if stop_reason() is not None or monotonic() + NTP_TIMEOUT_SECONDS > deadline:
            break
        try:
            ref = fresh_reference(ntp_query, monotonic)
            if monotonic() > deadline:
                raise ValueError("ntp_response_after_window_budget")
        except (OSError, ValueError, KeyError) as exc:
            attempts.append({"attempt": number, "reason": type(exc).__name__,
                             "detail": str(exc), "errno": getattr(exc, "errno", None),
                             "winerror": getattr(exc, "winerror", None)})
            if (number == 1 and isinstance(exc, TimeoutError)
                    and monotonic() + NTP_RETRY_DELAY_SECONDS + NTP_TIMEOUT_SECONDS <= deadline
                    and stop_reason() is None):
                sleep(NTP_RETRY_DELAY_SECONDS)
                continue
            break
        if attempts:
            append_event(log, {"event": "window_clock_recovered", "close_utc": probe._iso(target),
                               "source": ref.get("source", f"NTP:{NTP_HOST}"), "failed_attempts": attempts})
        return ref, bool(attempts)
    if stop_reason() is None:
        append_event(log, {"event": "window_clock_unavailable", "close_utc": probe._iso(target),
                           "source": f"NTP:{NTP_HOST}", "attempts": attempts,
                           "reason": attempts[-1]["reason"] if attempts else "window_budget_elapsed"})
    return None, False


def collect_watch(api, cfg, output, *, ntp_query, require_running, minutes,
                  monotonic=time.monotonic, sleep=time.sleep):
    summary = {"task": 61, "status": "blocked", "minutes": minutes, "windows_observed": 0,
               "windows_clock_unavailable": 0, "windows_clock_recovered": 0,
               "symbol_status_counts": {symbol: Counter() for symbol in shadow.SYMBOLS},
               "orders_sent": False, "telegram_sent": False, "authorizes_order": False,
               "production_entry_state": "not_accessed"}
    log = output / "shadow_events.jsonl"
    stop_marker = output / "stop.request"
    def stop_reason():
        if stop_marker.exists():
            return "stop_requested"
        if monotonic() >= deadline:
            return "duration_elapsed"
        return None

    try:
        if type(minutes) is not int or not 1 <= minutes <= MAX_WATCH_MINUTES:
            raise ValueError("invalid_watch_duration")
        deadline = monotonic() + minutes * 60
        if not probe.safety_ok(cfg):
            raise ValueError("unsafe_configuration")
        require_running()
        probe.guarded_account(api, cfg)
        ntp = fresh_reference(ntp_query, monotonic)
        account, observed_at = shadow.timed_account(api, cfg, ntp)
        summary["account_at_start"] = probe._account_snapshot(account)
        summary["account_observed_utc"] = probe._iso(observed_at)
        target = next_m15_close(_reference_epoch(ntp, monotonic))
        wake_at = ntp["mono_at_receipt"] + target + SETTLE_SECONDS - ntp["estimated_epoch_at_receipt"]
        summary["first_expected_close_utc"] = probe._iso(target)
        append_event(log, {"event": "watch_started", "first_close_utc": probe._iso(target)})
        with closing(shadow.open_shadow_store(output.parent)) as db:
            while (reason := stop_reason()) is None:
                wait = wake_at - monotonic()
                if wait > 0:
                    sleep(min(0.5, wait, max(0, deadline - monotonic())))
                    continue

                require_running()
                probe.guarded_account(api, cfg)
                window_deadline = min(deadline, wake_at + DETECTION_WINDOW_SECONDS - SETTLE_SECONDS)
                if monotonic() > window_deadline:
                    append_event(log, {"event": "window_missed", "close_utc": probe._iso(target),
                                       "reason": "monotonic_window_elapsed"})
                    steps = int((monotonic() - wake_at) // M15_SECONDS) + 1
                    target += steps * M15_SECONDS
                    wake_at += steps * M15_SECONDS
                    continue
                ntp, recovered = window_reference(
                    ntp_query, log, target, window_deadline, stop_reason, monotonic, sleep,
                )
                if ntp is None:
                    if stop_reason() is None:
                        summary["windows_clock_unavailable"] += 1
                    target += M15_SECONDS
                    wake_at += M15_SECONDS
                    continue
                if recovered:
                    summary["windows_clock_recovered"] += 1

                now = _reference_epoch(ntp, monotonic)
                wake_at = ntp["mono_at_receipt"] + target + SETTLE_SECONDS - ntp["estimated_epoch_at_receipt"]
                if now < target + SETTLE_SECONDS:
                    continue
                if now > target + DETECTION_WINDOW_SECONDS:
                    append_event(log, {"event": "window_missed", "close_utc": probe._iso(target),
                                       "observed_utc": probe._iso(now)})
                    target = next_m15_close(now)
                    wake_at = ntp["mono_at_receipt"] + target + SETTLE_SECONDS - ntp["estimated_epoch_at_receipt"]
                    continue

                if (reason := stop_reason()) is not None:
                    break
                # Re-read the local evidence for each close. Validation still requires
                # verified provenance and checks expiry at the time of assessment.
                registry = load_registry()
                summary["windows_observed"] += 1
                expected_bar = datetime.fromtimestamp(target - M15_SECONDS, probe.UTC).isoformat()
                close_utc = probe._iso(target)
                observation_deadline = min(target + DETECTION_WINDOW_SECONDS,
                                           ntp["estimated_epoch_at_receipt"] + REFERENCE_USE_MAX_SECONDS)
                for symbol in shadow.SYMBOLS:
                    if stop_reason() is not None:
                        break
                    if _reference_epoch(ntp, monotonic) > observation_deadline:
                        append_event(log, {"event": "symbol_clock_window_elapsed", "symbol": symbol,
                                           "close_utc": close_utc})
                        break
                    require_running()
                    probe.guarded_account(api, cfg)
                    try:
                        result = shadow.evaluate_symbol(
                            api, cfg, symbol, ntp, registry[symbol]["live"], db,
                            expected_bar=expected_bar, observation_deadline=observation_deadline,
                        )
                    except (ValueError, BacktestError, sqlite3.Error) as exc:
                        result = {"symbol": symbol, "status": "shadow_symbol_blocked", "reason": str(exc)}
                    probe.guarded_account(api, cfg)
                    append_event(log, {"event": "symbol_assessed", "close_utc": close_utc, "result": result})
                    summary["symbol_status_counts"][symbol][result["status"]] += 1
                target += M15_SECONDS
                wake_at += M15_SECONDS
        summary.update(status="finished", reason=reason)
    except KeyboardInterrupt:
        summary.update(status="finished", reason="keyboard_interrupt")
    except (probe.IdentityBlocked, TerminalChanged, OSError, ValueError, sqlite3.Error, KeyError) as exc:
        summary["reason"] = str(exc)
    with (output / "summary.json").open("x", encoding="utf-8") as stream:
        json.dump(summary, stream, allow_nan=False, ensure_ascii=False, indent=2)
    return 0 if summary["status"] == "finished" else 2
