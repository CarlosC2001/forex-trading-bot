import logging
import math
from datetime import date, datetime, timedelta, timezone

import MetaTrader5 as mt5
import pandas as pd


logger = logging.getLogger(__name__)

MT5_TERMINAL_PATH = r"C:\Program Files\MetaTrader 5\terminal64.exe"
MT5_INITIALIZE_TIMEOUT_MS = 15_000
MT5_TICK_MAX_AGE_SECONDS = 120
MT5_TICK_FUTURE_SKEW_SECONDS = 5
MAX_UTC_OFFSET_HOURS = 14
M15_SECONDS = 15 * 60
ICMARKETS_DST_SERVER = "ICMarketsSC-Demo"

TIMEFRAME_MAP = {
    "1m": mt5.TIMEFRAME_M1,
    "5m": mt5.TIMEFRAME_M5,
    "15m": mt5.TIMEFRAME_M15,
    "30m": mt5.TIMEFRAME_M30,
    "1h": mt5.TIMEFRAME_H1,
    "4h": mt5.TIMEFRAME_H4,
    "1d": mt5.TIMEFRAME_D1,
}


def _initialize_mt5():
    """Connect to the user's existing terminal with a bounded wait."""
    try:
        initialized = mt5.initialize(
            MT5_TERMINAL_PATH,
            timeout=MT5_INITIALIZE_TIMEOUT_MS,
        )
    except Exception as exc:
        raise RuntimeError(
            f"Falló la inicialización de MT5 en {MT5_TERMINAL_PATH}: {exc}"
        ) from exc

    if not initialized:
        error = mt5.last_error()
        raise RuntimeError(
            f"No se pudo conectar al terminal MT5 {MT5_TERMINAL_PATH} "
            f"(límite {MT5_INITIALIZE_TIMEOUT_MS} ms): {error}"
        )


def connect_mt5():
    _initialize_mt5()

    terminal = mt5.terminal_info()
    account = mt5.account_info()
    if terminal is None or account is None:
        error = mt5.last_error()
        raise RuntimeError(f"MT5 no devolvió estado de terminal/cuenta: {error}")
    if not getattr(terminal, "connected", True):
        raise RuntimeError("El terminal MT5 no está conectado al servidor.")

    trade_mode = getattr(account, "trade_mode", None)
    if trade_mode == mt5.ACCOUNT_TRADE_MODE_DEMO:
        account_label = "demo"
    elif trade_mode == mt5.ACCOUNT_TRADE_MODE_REAL:
        account_label = "real"
    elif trade_mode == getattr(mt5, "ACCOUNT_TRADE_MODE_CONTEST", object()):
        account_label = "contest"
    else:
        account_label = "desconocida"
    logger.info("MT5 conectado; tipo de cuenta: %s", account_label)
    return account


def _estimate_server_offset_hours(tick, now_utc, symbol):
    """Infer a whole-hour server offset only from a recent, coherent tick."""
    try:
        tick_time_msc = float(tick.time_msc)
    except (AttributeError, TypeError, ValueError):
        logger.warning("%s: tick sin time_msc válido; análisis omitido", symbol)
        return None, None

    if not math.isfinite(tick_time_msc) or tick_time_msc <= 0:
        logger.warning("%s: timestamp de tick inválido; análisis omitido", symbol)
        return None, None

    tick_epoch = tick_time_msc / 1000.0
    raw_delta_seconds = tick_epoch - now_utc.timestamp()
    offset_hours = int(round(raw_delta_seconds / 3600.0))
    tick_age_seconds = offset_hours * 3600.0 - raw_delta_seconds

    if abs(offset_hours) > MAX_UTC_OFFSET_HOURS:
        logger.warning("%s: desfase del tick fuera del rango horario válido; análisis omitido", symbol)
        return None, None
    if (
        tick_age_seconds < -MT5_TICK_FUTURE_SKEW_SECONDS
        or tick_age_seconds > MT5_TICK_MAX_AGE_SECONDS
    ):
        logger.warning("%s: tick antiguo o incoherente con el reloj UTC; análisis omitido", symbol)
        return None, None

    return offset_hours, tick_epoch


def calibrate_live_tick_timestamp(tick, now_utc, symbol, server):
    """Validate a live tick timestamp using the existing offset estimator.

    The MT5 tick's source timestamp is returned unchanged as ``raw_time_msc``.
    A nonzero offset is accepted only for the specifically calibrated
    ICMarketsSC-Demo server and only for the +2/+3-hour offsets already used
    by the live candle normalization. Historical rates are not handled here.
    """
    if not isinstance(now_utc, datetime) or now_utc.tzinfo is None:
        logger.warning("%s: referencia UTC ingenua o inválida; calibración omitida", symbol)
        return None

    try:
        raw_time_msc = tick.time_msc
        numeric_time_msc = float(raw_time_msc)
        raw_time_seconds = int(tick.time)
        bid = float(tick.bid)
        ask = float(tick.ask)
    except (AttributeError, TypeError, ValueError, OverflowError):
        logger.warning("%s: tick incompleto para validar tiempo y cotización", symbol)
        return None

    if (
        not math.isfinite(numeric_time_msc)
        or numeric_time_msc <= 0
        or not numeric_time_msc.is_integer()
        or not math.isfinite(bid)
        or not math.isfinite(ask)
    ):
        logger.warning("%s: timestamp o precios de tick inválidos", symbol)
        return None
    if bid <= 0 or ask <= 0 or ask < bid:
        logger.warning("%s: Bid/Ask incoherentes; calibración omitida", symbol)
        return None
    if raw_time_seconds != int(numeric_time_msc) // 1000:
        logger.warning("%s: time y time_msc del tick no concuerdan", symbol)
        return None

    offset_hours, raw_epoch = _estimate_server_offset_hours(tick, now_utc, symbol)
    if offset_hours is None:
        return None
    if offset_hours != 0 and not (
        server == ICMARKETS_DST_SERVER and offset_hours in (2, 3)
    ):
        logger.warning(
            "%s: offset vivo no permitido para el servidor configurado (%s h)",
            symbol,
            offset_hours,
        )
        return None

    effective_utc_epoch = raw_epoch - offset_hours * 3600
    age_seconds = now_utc.timestamp() - effective_utc_epoch
    if (
        not math.isfinite(effective_utc_epoch)
        or age_seconds < -MT5_TICK_FUTURE_SKEW_SECONDS
        or age_seconds > MT5_TICK_MAX_AGE_SECONDS
    ):
        logger.warning("%s: timestamp efectivo antiguo o futuro", symbol)
        return None

    return {
        "raw_time_msc": raw_time_msc,
        "raw_time_epoch": raw_epoch,
        "offset_hours": offset_hours,
        "effective_utc_epoch": effective_utc_epoch,
        "age_seconds": age_seconds,
    }


def _nth_sunday(year, month, occurrence):
    first_day = date(year, month, 1)
    days_until_sunday = (6 - first_day.weekday()) % 7
    return first_day + timedelta(days=days_until_sunday + 7 * (occurrence - 1))


def _icmarkets_transition_in_range(raw_times):
    """Return a crossed transition date; omit data because rates lack per-bar offsets."""
    if not raw_times:
        return None

    first_date = min(raw_times).date()
    last_date = max(raw_times).date()
    for year in range(first_date.year, last_date.year + 1):
        transition_dates = (
            _nth_sunday(year, 3, 2),  # US DST begins: second Sunday in March.
            _nth_sunday(year, 11, 1),  # US DST ends: first Sunday in November.
        )
        for transition_date in transition_dates:
            if first_date <= transition_date <= last_date:
                return transition_date
    return None


def _validate_m15_positions(df, tick_epoch, offset_hours, now_utc, symbol):
    """Require row 0 to be the current M15 bar and row 1 the latest closed bar."""
    current_open_epoch = math.floor(now_utc.timestamp() / M15_SECONDS) * M15_SECONDS
    current_open = pd.to_datetime(current_open_epoch, unit="s", utc=True)
    tick_utc_epoch = tick_epoch - offset_hours * 3600
    tick_bar_open = math.floor(tick_utc_epoch / M15_SECONDS) * M15_SECONDS

    if tick_bar_open != current_open_epoch:
        logger.warning("%s: tick reciente fuera del periodo M15 actual; análisis omitido", symbol)
        return False
    if len(df) < 2 or df.index[-1] != current_open:
        logger.warning("%s: posición 0 no corresponde a la vela M15 actual; análisis omitido", symbol)
        return False

    latest_closed = df.index[
        (df.index < current_open)
        & ((df.index + timedelta(seconds=M15_SECONDS)) <= now_utc)
    ]
    if latest_closed.empty or df.index[-2] != latest_closed[-1]:
        logger.warning("%s: posición 1 no corresponde a la última vela cerrada; análisis omitido", symbol)
        return False
    return True


def get_mt5_dataframe(symbol, timeframe, candles=250, *, select_symbol=True):
    if timeframe not in TIMEFRAME_MAP:
        raise ValueError(f"TIMEFRAME no soportado: {timeframe!r}")
    if not isinstance(candles, int) or candles < 1:
        raise ValueError("candles debe ser un entero positivo")

    info = mt5.symbol_info(symbol)
    if info is None:
        logger.warning("%s: símbolo no encontrado en MT5", symbol)
        return pd.DataFrame()
    if not info.visible and (not select_symbol or not mt5.symbol_select(symbol, True)):
        logger.warning("%s: no se pudo seleccionar el símbolo en MT5", symbol)
        return pd.DataFrame()

    try:
        tick = mt5.symbol_info_tick(symbol)
    except Exception:
        logger.warning("%s: no se pudo obtener un tick para normalizar las velas; análisis omitido", symbol)
        return pd.DataFrame()
    tick_reference_utc = datetime.now(timezone.utc)
    offset_hours, tick_epoch = _estimate_server_offset_hours(tick, tick_reference_utc, symbol)
    if offset_hours is None:
        return pd.DataFrame()

    server = None
    if offset_hours != 0:
        try:
            account = mt5.account_info()
            server = getattr(account, "server", None) if account is not None else None
        except Exception:
            server = None
        if server != ICMARKETS_DST_SERVER or offset_hours not in (2, 3):
            logger.warning(
                "%s: no hay una regla horaria histórica validada para este servidor; análisis omitido",
                symbol,
            )
            return pd.DataFrame()

    rates = mt5.copy_rates_from_pos(symbol, TIMEFRAME_MAP[timeframe], 0, candles)
    if rates is None or len(rates) == 0:
        logger.warning("%s: MT5 no devolvió velas (%s)", symbol, mt5.last_error())
        return pd.DataFrame()

    df = pd.DataFrame(rates)
    required = {"time", "open", "high", "low", "close"}
    if not required.issubset(df.columns):
        logger.error("%s: respuesta de velas sin columnas OHLC completas", symbol)
        return pd.DataFrame()

    raw_times = pd.to_datetime(df["time"], unit="s", utc=True, errors="coerce")
    valid_times = raw_times.notna()
    df = df.loc[valid_times].copy()
    raw_times = raw_times.loc[valid_times]
    if df.empty:
        logger.warning("%s: no hay timestamps de velas válidos; análisis omitido", symbol)
        return pd.DataFrame()

    if offset_hours != 0:
        transition_date = _icmarkets_transition_in_range(list(raw_times))
        if transition_date is not None:
            logger.warning(
                "%s: el historial cruza el cambio estacional del servidor (%s); análisis omitido",
                symbol,
                transition_date.isoformat(),
            )
            return pd.DataFrame()

    df["time"] = raw_times - pd.to_timedelta(offset_hours * 3600, unit="s")
    df.rename(
        columns={
            "open": "Open",
            "high": "High",
            "low": "Low",
            "close": "Close",
            "tick_volume": "Volume",
            "real_volume": "RealVolume",
            "spread": "SpreadPoints",
        },
        inplace=True,
    )
    df.set_index("time", inplace=True)
    df = df[~df.index.duplicated(keep="last")].sort_index()

    for column in ("Open", "High", "Low", "Close"):
        df[column] = pd.to_numeric(df[column], errors="coerce")
    df = df.dropna(subset=["Open", "High", "Low", "Close"])
    if not df.empty:
        valid = (
            (df[["Open", "High", "Low", "Close"]] > 0).all(axis=1)
            & (df["High"] >= df[["Open", "Close", "Low"]].max(axis=1))
            & (df["Low"] <= df[["Open", "Close", "High"]].min(axis=1))
        )
        df = df.loc[valid]

    # Keep the forming row for strategy.py, which analyzes df.iloc[-2].
    now_utc = datetime.now(timezone.utc)
    future_rows = df.index > now_utc
    if future_rows.any():
        logger.warning("%s: se descartaron velas con timestamp futuro", symbol)
        df = df.loc[~future_rows]

    if timeframe == "15m" and not df.empty:
        if not _validate_m15_positions(df, tick_epoch, offset_hours, now_utc, symbol):
            return pd.DataFrame()
    return df
