"""Offline preflight PRACTICE, de lectura y sin inicializar MT5.

Este informe no constituye autorización ni demuestra que el terminal esté
conectado. No importa el gestor de órdenes ni acepta un parámetro de activación.
"""
import json
from datetime import datetime, timezone
from pathlib import Path

from demo_sessions import CalendarError, load_dated_calendar, session_kind

SYMBOLS = ("EURUSD", "GBPUSD", "USDJPY", "XAUUSD", "BTCUSD")


def inspect_profile(profile, now):
    if profile.get("server") != "ICMarketsSC-Demo":
        raise ValueError("servidor no autorizado")
    items = profile.get("symbols")
    if not isinstance(items, dict) or set(items) != set(SYMBOLS):
        raise ValueError("perfil de símbolos incompleto")
    result = {"mode": "PRACTICE_PREPARATION_ONLY", "may_send_orders": False,
              "account_and_terminal": "not_checked_offline", "execution_integration": "not_implemented",
              "symbols": {}}
    for symbol in SYMBOLS:
        row = items[symbol]
        if not isinstance(row, dict):
            raise ValueError("perfil de símbolo inválido")
        try:
            calendar = load_dated_calendar(row.get("calendar"), now, server="ICMarketsSC-Demo", symbol=symbol)
            state = session_kind(calendar, now)
        except (CalendarError, TypeError, ValueError):
            state = "calendar_missing_or_expired"
        result["symbols"][symbol] = {"analysis_enabled": row.get("analyze") is True,
                                     "entries_enabled": row.get("entries") is True,
                                     "session": state, "order_permission": False}
    return result


def main():
    path = Path(__file__).resolve().parent / "MULTI_DEMO_PROFILE.json"
    with path.open(encoding="utf-8-sig") as stream:
        data = json.load(stream)
    print(json.dumps(inspect_profile(data, datetime.now(timezone.utc)), indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
