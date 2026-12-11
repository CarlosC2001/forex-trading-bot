"""Observador DEMO aislado. No autoriza ni envía órdenes."""
import argparse
import hashlib
import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

SYMBOLS = ("EURUSD", "GBPUSD", "USDJPY", "XAUUSD", "BTCUSD")
UTC = timezone.utc


def fields(row, names):
    return {name: getattr(row, name, None) for name in names}


def collect(api, identity, now):
    account, terminal = api.account_info(), api.terminal_info()
    if (account is None or terminal is None or not terminal.connected
            or account.trade_mode != api.ACCOUNT_TRADE_MODE_DEMO
            or account.server != "ICMarketsSC-Demo" or account.login != identity["EXPECTED_ACCOUNT_LOGIN"]
            or account.currency != "USD"):
        raise ValueError("account_changed_or_not_authorized")
    positions, orders = api.positions_get(), api.orders_get()
    if positions is None or orders is None:
        raise ValueError("positions_or_orders_unavailable")
    # Ventana amplia observacional. Los límites y epochs no están acreditados.
    deals = api.history_deals_get(now - timedelta(days=3), now + timedelta(hours=4))
    if deals is None:
        raise ValueError("history_unavailable")
    position_fields = ("ticket", "identifier", "symbol", "type", "magic", "volume", "price_open", "sl", "tp", "profit", "swap")
    deal_fields = ("ticket", "order", "position_id", "time", "time_msc", "symbol", "type", "entry", "magic", "volume", "price", "profit", "commission", "swap", "fee")
    order_fields = ("ticket", "symbol", "type", "magic", "volume_current", "price_open", "sl", "tp")
    result = {"observed_utc": now.isoformat(), "balance": account.balance, "equity": account.equity,
              "margin": account.margin, "margin_free": account.margin_free,
              "positions": [fields(p, position_fields) for p in positions],
              "orders": [fields(o, order_fields) for o in orders],
              "deals": [fields(d, deal_fields) for d in deals], "symbols": {},
              "external_positions": sum(getattr(p, "magic", None) != identity["BOT_MAGIC"] for p in positions),
              "external_orders": sum(getattr(o, "magic", None) != identity["BOT_MAGIC"] for o in orders),
              "daily_pl": {"status": "blocked_unverified_history_coverage", "limit_pct": 1.0},
              "entries_authorized": False}
    for symbol in SYMBOLS:
        tick = api.symbol_info_tick(symbol)
        bars = api.copy_rates_from_pos(symbol, api.TIMEFRAME_M15, 1, 1)
        result["symbols"][symbol] = {"tick": fields(tick, ("time", "time_msc", "bid", "ask", "flags")) if tick else None,
                                      "closed_m15_raw": dict(zip(bars.dtype.names, [v.item() for v in bars[0]])) if bars is not None and len(bars) else None,
                                      "time_basis": "raw_unverified"}
    return result


def append_observation(path, snapshot, previous, interval):
    now = datetime.fromisoformat(snapshot["observed_utc"])
    old = previous.get("observed_utc")
    snapshot["interruption"] = bool(old and (now - datetime.fromisoformat(old)).total_seconds() > interval * 2.5)
    prior = previous.get("deals", {})
    current = {str(d["ticket"]): hashlib.sha256(json.dumps(d, sort_keys=True, allow_nan=False).encode()).hexdigest() for d in snapshot["deals"]}
    snapshot["history_discontinuity"] = {"previously_seen_missing": sorted(set(prior) - set(current)),
                                           "changed": sorted(k for k in current.keys() & prior.keys() if current[k] != prior[k]),
                                           "qualification": "ventana móvil; ausencia no demuestra pérdida de datos"}
    snapshot["duplicate_deal_tickets"] = len(snapshot["deals"]) - len(current)
    snapshot["duplicate_candles"] = [s for s in SYMBOLS if snapshot["symbols"][s]["closed_m15_raw"] is not None
                                      and snapshot["symbols"][s]["closed_m15_raw"] == previous.get("candles", {}).get(s)]
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(snapshot, ensure_ascii=False, allow_nan=False) + "\n")
        stream.flush(); os.fsync(stream.fileno())
    return {"observed_utc": snapshot["observed_utc"], "deals": current,
            "candles": {s: snapshot["symbols"][s]["closed_m15_raw"] for s in SYMBOLS}}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--terminal-path", required=True)
    parser.add_argument("--interval", type=int, default=60, choices=range(30, 301))
    args = parser.parse_args()
    root = Path(__file__).resolve().parent
    sys.path.append(str(root.parent))
    import MetaTrader5 as mt5
    from continuous_demo import legacy_identity
    from backtesting.diagnostics.tarea50_tick_compare import query_independent_utc
    from diagnosticar_deal_clock_actual import reference_utc
    identity = legacy_identity(root.parent)
    if not mt5.initialize(path=args.terminal_path, timeout=10000):
        raise SystemExit("terminal_no_disponible")
    path = root / "observacion_demo.jsonl"
    previous = {}
    try:
        if path.exists():
            with path.open(encoding="utf-8") as f:
                for line in f:
                    record = json.loads(line)
                    previous = {"observed_utc": record["observed_utc"],
                                "deals": {str(d["ticket"]): hashlib.sha256(json.dumps(d, sort_keys=True, allow_nan=False).encode()).hexdigest() for d in record["deals"]},
                                "candles": {s: record["symbols"][s]["closed_m15_raw"] for s in SYMBOLS}}
        while True:
            try:
                ref = query_independent_utc()
                now, quality = reference_utc(ref, mono_now=time.monotonic(), wall_now=time.time())
                snapshot = collect(mt5, identity, now)
                snapshot["utc_reference"] = quality
                previous = append_observation(path, snapshot, previous, args.interval)
            except (OSError, ValueError, RuntimeError) as exc:
                # Never substitute system time or an empty history for missing data.
                print("observación omitida:", type(exc).__name__, str(exc), flush=True)
                with (root / "observacion_demo_errores.jsonl").open("a", encoding="utf-8") as errors:
                    errors.write(json.dumps({"system_utc_unverified": datetime.now(UTC).isoformat(),
                                             "error_type": type(exc).__name__, "detail": str(exc)}) + "\n")
                    errors.flush(); os.fsync(errors.fileno())
            time.sleep(args.interval)
    except KeyboardInterrupt:
        pass
    finally:
        mt5.shutdown()


if __name__ == "__main__":
    main()
