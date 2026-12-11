"""Save a current-only MT5 DEMO symbol specification snapshot, read-only."""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

import MetaTrader5 as mt5

import config


FIELDS = (
    "point", "digits", "trade_tick_size", "trade_tick_value",
    "trade_tick_value_profit", "trade_tick_value_loss", "trade_contract_size",
    "currency_base", "currency_profit", "currency_margin", "volume_min",
    "volume_max", "volume_step", "trade_calc_mode", "trade_mode", "trade_exemode",
    "spread", "spread_float", "swap_mode", "swap_long", "swap_short",
    "swap_rollover3days", "trade_stops_level", "trade_freeze_level",
    "margin_initial", "margin_maintenance", "margin_hedged",
)


def _json_value(value):
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if hasattr(value, "item"):
        return value.item()
    return str(value)


def capture(output_path: str | Path) -> dict:
    target = Path(output_path)
    if target.exists():
        raise FileExistsError(f"Refusing to overwrite {target}.")
    if not mt5.initialize(timeout=15_000):
        raise RuntimeError(f"MT5 initialize failed: {mt5.last_error()}")
    try:
        account = mt5.account_info()
        if (
            account is None
            or int(account.login) != int(config.EXPECTED_ACCOUNT_LOGIN)
            or account.server != config.EXPECTED_SERVER
            or account.trade_mode != mt5.ACCOUNT_TRADE_MODE_DEMO
        ):
            raise RuntimeError("Active terminal is not the configured authorized DEMO account.")

        snapshot = {
            "captured_at_utc": datetime.now(timezone.utc).isoformat(),
            "account_type": "DEMO",
            "account_server": account.server,
            "data_scope": "current symbol_info values only; not historical specifications",
            "symbols": {},
        }
        for symbol in config.PAIRS:
            info = mt5.symbol_info(symbol)
            if info is None:
                snapshot["symbols"][symbol] = {
                    "status": "unavailable",
                    "mt5_error": _json_value(mt5.last_error()),
                }
                continue
            snapshot["symbols"][symbol] = {
                "status": "captured",
                **{field: _json_value(getattr(info, field, None)) for field in FIELDS},
            }

        target.parent.mkdir(parents=True, exist_ok=True)
        temp = target.with_name(target.name + ".partial")
        if temp.exists():
            raise FileExistsError(f"Refusing to reuse snapshot staging file {temp}.")
        try:
            with temp.open("x", encoding="utf-8") as handle:
                json.dump(snapshot, handle, indent=2, sort_keys=True, ensure_ascii=False)
                handle.flush()
            temp.replace(target)
        except BaseException:
            if temp.exists():
                temp.unlink()
            raise
        return snapshot
    finally:
        mt5.shutdown()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, help="New JSON path; existing files are refused")
    args = parser.parse_args()
    print(json.dumps(capture(args.output), indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
