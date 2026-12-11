"""Auditoría de evidencia multiinstrumento. Solo lectura; no importa MetaTrader5.

Uso: python diagnostico_preflight_offline.py --profile MULTI_DEMO_PROFILE.json

No genera, renueva ni modifica la evidencia de deal_clock.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path


def audit(profile_path: Path, now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    data = json.loads(profile_path.read_text(encoding="utf-8-sig"))
    base = profile_path.resolve().parent
    if str(base) not in sys.path:
        sys.path.insert(0, str(base))
    from deal_history_clock import HistoryClock

    result = {
        "checked_at_utc": now.isoformat(),
        "deal_clock": "BLOCKED",
        "deal_clock_reason": None,
        "symbols": {},
        "safe_to_activate": False,
        "note": "Diagnóstico estático; no verifica cuenta, MT5 ni cotizaciones. No envía órdenes.",
    }
    evidence = data.get("deal_clock")
    if evidence is None:
        result["deal_clock_reason"] = "deal_clock ausente: el diagnóstico histórico observation_only no acredita un día nuevo"
    elif isinstance(evidence, dict) and evidence.get("observation_only"):
        result["deal_clock_reason"] = "observation_only no constituye evidencia autorizada para operar"
    else:
        try:
            clock = HistoryClock(evidence, now, server=data.get("server"),
                                 namespace=data.get("authorized_namespace"))
            begin = now.replace(hour=0, minute=0, second=0, microsecond=0)
            clock.windows(begin, now)
            result["deal_clock"] = "STRUCTURE_AND_COVERAGE_OK"
            result["deal_clock_reason"] = (
                "Comprobación estructural únicamente: NO valida que las fuentes sean verdaderas ni los deals del bróker"
            )
        except (ValueError, TypeError, KeyError, OverflowError) as exc:
            result["deal_clock_reason"] = str(exc)
    for symbol, settings in data.get("symbols", {}).items():
        if not isinstance(settings, dict):
            result["symbols"][symbol] = {"status": "INVALID", "missing": ["settings"]}
            continue
        missing = [key for key in ("calendar", "swap_snapshot", "costs",
                                   "entry_slippage_points", "stop_slippage_points")
                   if settings.get(key) is None]
        result["symbols"][symbol] = {
            "status": "ANALYSIS_ONLY" if settings.get("analyze") and not settings.get("entries") else
                      "ENTRY_FLAG_SET_REQUIRES_LIVE_VALIDATION" if settings.get("entries") else "DISABLED",
            "evidence_missing": missing,
        }
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(audit(args.profile), indent=2, ensure_ascii=False))
    return 0  # Es una auditoría de solo lectura; no interpreta el resultado como permiso de trading.


if __name__ == "__main__":
    raise SystemExit(main())
