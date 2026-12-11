"""Consulta observacional del historial MT5 por hipótesis horarias (SOLO LECTURA).

No produce evidencia autorizada de deal_clock, no modifica archivos persistentes,
no inicia gestores y nunca envía ni modifica órdenes. Un informe puede mostrar
ambigüedad y NO habilita entradas automáticas.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

UTC = timezone.utc
SERVER = "ICMarketsSC-Demo"
OFFSETS = (0, 2, 3)
MAX_CLOCK_SKEW = 0.75
MAX_NTP_RTT = 0.5


def reference_utc(ref: dict, *, mono_now: float, wall_now: float) -> tuple[datetime, dict]:
    """Valida una muestra NTP reciente sin asumir un offset de ticks/deals."""
    if not isinstance(ref, dict) or not str(ref.get("source", "")).startswith("NTP:"):
        raise ValueError("fuente_ntp_no_verificada")
    try:
        epoch = float(ref["estimated_epoch_at_receipt"])
        mono = float(ref["mono_at_receipt"])
        rtt = float(ref["round_trip_seconds"])
    except (KeyError, TypeError, ValueError, OverflowError) as exc:
        raise ValueError("referencia_ntp_incompleta") from exc
    if not all(map(math.isfinite, (epoch, mono, rtt, mono_now, wall_now))):
        raise ValueError("referencia_ntp_no_finita")
    age = mono_now - mono
    if not 0 <= age <= 3 or not 0 <= rtt <= MAX_NTP_RTT:
        raise ValueError("referencia_ntp_caducada_o_lenta")
    timestamp = epoch + age
    deviation = wall_now - timestamp
    if abs(deviation) > MAX_CLOCK_SKEW:
        raise ValueError("reloj_de_windows_divergente")
    return datetime.fromtimestamp(timestamp, UTC), {
        "source": ref["source"], "round_trip_seconds": round(rtt, 4),
        "windows_minus_ntp_seconds": round(deviation, 4),
        "age_seconds": round(age, 4),
    }


def verify_identity(api: Any, config: Any) -> tuple[Any, Any]:
    account, terminal = api.account_info(), api.terminal_info()
    if (account is None or terminal is None or getattr(terminal, "connected", None) is not True
            or getattr(account, "trade_mode", None) != api.ACCOUNT_TRADE_MODE_DEMO
            or getattr(account, "server", None) != SERVER
            or getattr(config, "EXPECTED_SERVER", None) != SERVER
            or getattr(account, "login", None) != getattr(config, "EXPECTED_ACCOUNT_LOGIN", None)
            or getattr(account, "currency", None) != "USD"):
        raise ValueError("identidad_demo_no_acreditada")
    return account, terminal


def raw_time(row: Any) -> datetime:
    secs = getattr(row, "time", None)
    millis = getattr(row, "time_msc", None)
    if type(secs) is not int or type(millis) is not int or millis <= 0 or millis // 1000 != secs:
        raise ValueError("deal_time_y_time_msc_incoherentes")
    return datetime(1970, 1, 1, tzinfo=UTC) + timedelta(milliseconds=millis)


def collect(api: Any, config: Any, now: datetime, *, clock_report: dict) -> dict:
    """Solo queries MT5. No usa el modo operativo ni cambia archivos del proyecto."""
    verify_identity(api, config)
    positions, orders = api.positions_get(), api.orders_get()
    if positions is None or orders is None:
        raise ValueError("exposicion_o_ordenes_no_disponibles")
    if now.tzinfo is None or now.utcoffset() != timedelta(0):
        raise ValueError("utc_verificado_requerido")
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    if not hasattr(api, "DEAL_TYPE_BUY") or not hasattr(api, "DEAL_TYPE_SELL"):
        raise ValueError("tipos_de_deal_no_verificados")
    trade_types = (api.DEAL_TYPE_BUY, api.DEAL_TYPE_SELL)
    observations: dict[int, tuple] = {}
    windows = []
    for offset in OFFSETS:
        # Ampliar límites para observar candidatos; NO demuestra inclusión
        # exhaustiva ni la semántica del reloj de consulta.
        left = midnight + timedelta(hours=offset-4)
        right = now + timedelta(hours=offset+4)
        rows = api.history_deals_get(left, right)
        if rows is None:
            raise ValueError("history_deals_get_indisponible")
        windows.append({"query_offset_hypothesis": offset, "returned_count": len(rows),
                        "start_supplied_utc": left.isoformat(), "end_supplied_utc": right.isoformat()})
        for d in rows:
            ticket = getattr(d, "ticket", None)
            if type(ticket) is not int or ticket <= 0:
                raise ValueError("ticket_deal_invalido")
            stamp = raw_time(d)
            signature = (stamp, getattr(d, "type", None), getattr(d, "symbol", None),
                         getattr(d, "volume", None), getattr(d, "profit", None),
                         getattr(d, "commission", None), getattr(d, "swap", None),
                         getattr(d, "fee", None))
            if ticket in observations and observations[ticket] != signature:
                raise ValueError("mismo_ticket_con_datos_contradictorios")
            observations[ticket] = signature
    trade_rows = [row for row in observations.values() if row[1] in trade_types]
    possible = certain = 0
    ambiguous = 0
    for row in trade_rows:
        raw = row[0]
        candidates = [raw-timedelta(hours=off) for off in OFFSETS]
        included = [midnight <= t <= now for t in candidates]
        possible += any(included)
        certain += all(included)
        ambiguous += any(included) and not all(included)

    return {
        "tipo": "observacion_deals_multioffset_no_autorizante",
        "capturado_utc": now.isoformat(),
        "servidor_demo_validado": True,
        "reloj_independiente": clock_report,
        "posiciones_abiertas": len(positions), "ordenes_pendientes": len(orders),
        "ventana_utc_referencial": {"inicio": midnight.isoformat(), "fin": now.isoformat()},
        "consultas_por_hipotesis": windows,
        "deals_unicos_observados": len(observations),
        "deals_compra_venta_observados": len(trade_rows),
        "deals_compra_venta_posibles_hoy": possible,
        "deals_compra_venta_en_todas_las_hipotesis_hoy": certain,
        "deals_compra_venta_con_dia_ambiguo": ambiguous,
        "offset_consultas_actual_acreditado": False,
        "offset_epoch_deals_actual_acreditado": False,
        "cobertura_pl_diario_acreditada": False,
        "puede_generar_deal_clock": False,
        "safe_to_activate": False,
        "nota": ("La muestra no contiene un evento reciente acotado por UTC independiente. "
                 "Consultar hipótesis y observar deals no demuestra exhaustividad ni offset vigente. "
                 "No usar este informe para rellenar deal_clock ni autorizar entradas."),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--terminal-path", required=True, type=Path)
    args = parser.parse_args()
    terminal = args.terminal_path.resolve()
    if not terminal.is_file() or terminal.name.lower() != "terminal64.exe":
        print("ERROR: terminal MT5 no acreditado", file=sys.stderr)
        return 2
    root = Path(__file__).resolve().parent.parent
    sys.path.insert(0, str(root))
    try:
        import config
        import MetaTrader5 as mt5
        from backtesting.diagnostics.tarea50_tick_compare import query_independent_utc
        ref = query_independent_utc()
        now, quality = reference_utc(ref, mono_now=time.monotonic(), wall_now=time.time())
        if not mt5.initialize(path=str(terminal), timeout=10_000):
            raise ValueError("no_se_pudo_conectar_a_terminal_demo")
        try:
            output = collect(mt5, config, now, clock_report=quality)
        finally:
            mt5.shutdown()
        print(json.dumps(output, indent=2, ensure_ascii=False, allow_nan=False))
        return 0
    except (OSError, RuntimeError, ValueError, KeyError, TypeError) as exc:
        # No imprimir login/tickets; un error de API puede incluir identificadores.
        print(f"ERROR: diagnostico_no_concluyente ({type(exc).__name__})", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
