"""One bounded MT5 read-only clock/quote probe for Tarea 38."""

from __future__ import annotations

import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import MetaTrader5 as mt5
import config


output_dir = Path(sys.argv[1]).resolve()
independent_before = datetime.fromisoformat(sys.argv[2]).astimezone(timezone.utc)
output_dir.mkdir(parents=True, exist_ok=True)
event_path = output_dir / "clock_stages.jsonl"
report_path = output_dir / "clock_probe.json"
started = time.monotonic()
initialized = False
report = {
    "status": "running",
    "independent_utc_reference_before": independent_before.isoformat(),
    "python_version": sys.version.split()[0],
    "symbols": ["EURUSD", "GBPUSD"],
    "samples_per_symbol": 3,
    "configuration": {
        "TRADING_MODE": config.TRADING_MODE,
        "ALLOW_REAL_TRADING": config.ALLOW_REAL_TRADING,
        "ENABLE_CONSERVATIVE_RISK": config.ENABLE_CONSERVATIVE_RISK,
    },
    "order_api_called": False,
    "persistent_trading_state_touched": False,
}


def utc_now():
    return datetime.now(timezone.utc)


def log(stage, state, **fields):
    row = {
        "time_utc_system": utc_now().isoformat(),
        "elapsed_seconds": round(time.monotonic() - started, 4),
        "stage": stage,
        "state": state,
        **fields,
    }
    with event_path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(row, sort_keys=True) + "\n")
        stream.flush()


def err():
    try:
        return mt5.last_error()
    except Exception as exc:
        return type(exc).__name__


def main():
    global initialized
    log("python_process", "started", system_utc=utc_now().isoformat())
    log("mt5_import", "finished", package_version=getattr(mt5, "__version__", None))
    log("mt5_initialize", "started")
    t0 = time.monotonic()
    initialized = bool(mt5.initialize())
    if not initialized:
        log("mt5_initialize", "failed", duration_seconds=round(time.monotonic() - t0, 4), last_error=err())
        report["status"] = "blocked"
        report["blocking_stage"] = "mt5_initialize"
        report["last_error"] = err()
        return
    log("mt5_initialize", "finished", duration_seconds=round(time.monotonic() - t0, 4))

    log("validate_demo_identity", "started")
    terminal = mt5.terminal_info()
    account = mt5.account_info()
    if terminal is None or account is None:
        log("validate_demo_identity", "failed", last_error=err())
        report["status"] = "blocked"
        report["blocking_stage"] = "validate_demo_identity"
        return
    identity = {
        "terminal_connected": bool(getattr(terminal, "connected", False)),
        "server": getattr(account, "server", None),
        "server_matches_authorized": getattr(account, "server", None) == config.EXPECTED_SERVER,
        "authorized_login_matches": int(getattr(account, "login", 0) or 0) == int(config.EXPECTED_ACCOUNT_LOGIN),
        "account_is_demo": getattr(account, "trade_mode", None) == mt5.ACCOUNT_TRADE_MODE_DEMO,
    }
    report["identity"] = identity
    log("validate_demo_identity", "finished", **identity)
    if not all((identity["terminal_connected"], identity["server_matches_authorized"],
                identity["authorized_login_matches"], identity["account_is_demo"])):
        report["status"] = "blocked"
        report["blocking_stage"] = "validate_demo_identity"
        return

    samples = {symbol: [] for symbol in report["symbols"]}
    for sample_index in range(1, 4):
        for symbol in report["symbols"]:
            stage_name = f"sample_{sample_index}_{symbol}"
            before = utc_now()
            log(stage_name, "started", system_utc_before=before.isoformat())
            try:
                info = mt5.symbol_info(symbol)
                tick = mt5.symbol_info_tick(symbol) if info is not None else None
            except Exception as exc:
                log(stage_name, "failed", error_type=type(exc).__name__, last_error=err())
                samples[symbol].append({"sample": sample_index, "error": type(exc).__name__})
                continue
            after = utc_now()
            if info is None or tick is None:
                log(stage_name, "failed", system_utc_after=after.isoformat(), last_error=err())
                samples[symbol].append({"sample": sample_index, "error": "symbol_info_or_tick_none", "last_error": err()})
                continue
            row = {
                "sample": sample_index,
                "system_utc_before_call": before.isoformat(),
                "system_utc_after_call": after.isoformat(),
                "tick_time_original": getattr(tick, "time", None),
                "tick_time_msc_original": getattr(tick, "time_msc", None),
                "symbol_info_time_original": getattr(info, "time", None),
                "symbol_info_time_msc_original": getattr(info, "time_msc", None),
                "bid": getattr(tick, "bid", None),
                "ask": getattr(tick, "ask", None),
                "last": getattr(tick, "last", None),
                "flags": getattr(tick, "flags", None),
                "select": getattr(info, "select", None),
                "visible": getattr(info, "visible", None),
                "spread_points": getattr(info, "spread", None),
                "bid_ask_valid": (
                    float(getattr(tick, "bid", 0) or 0) > 0
                    and float(getattr(tick, "ask", 0) or 0) >= float(getattr(tick, "bid", 0) or 0)
                ),
            }
            samples[symbol].append(row)
            log(stage_name, "finished", system_utc_after=after.isoformat(),
                time_msc_original=row["tick_time_msc_original"], bid=row["bid"], ask=row["ask"], flags=row["flags"])
        if sample_index < 3:
            time.sleep(1.0)
    report["samples"] = samples
    report["status"] = "completed"


try:
    main()
except Exception as exc:
    report["status"] = "failed"
    report["error_type"] = type(exc).__name__
    log("diagnostic", "failed", error_type=type(exc).__name__)
finally:
    if initialized:
        log("mt5_shutdown", "started")
        try:
            mt5.shutdown()
            log("mt5_shutdown", "finished")
        except Exception as exc:
            log("mt5_shutdown", "failed", error_type=type(exc).__name__)
    report["finished_system_utc"] = utc_now().isoformat()
    report["elapsed_seconds"] = round(time.monotonic() - started, 4)
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    print(json.dumps(report, indent=2, sort_keys=True))

if report["status"] != "completed":
    raise SystemExit(2)
