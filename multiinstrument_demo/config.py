import hashlib
import os
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parent


PAIRS = [
    "EURUSD",
    "GBPUSD",
    "USDJPY",
    "XAUUSD",
    "BTCUSD"
]

TIMEFRAME = "15m"

CANDLES = 250

# AUTO_TRADING se conserva por compatibilidad con instalaciones antiguas.
# El modo explícito TRADING_MODE es la única fuente de autorización.
AUTO_TRADING = False
LOT_SIZE = 0.01

# Modos permitidos: "signals" (solo análisis), "demo" o "real".
# El valor seguro por defecto nunca envía órdenes.
TRADING_MODE = "signals"
ALLOW_REAL_TRADING = False

# El sizing conservador queda instalado pero inactivo. Solo puede habilitarse
# para DEMO y requiere presupuestos/costes explícitos por símbolo.
ENABLE_CONSERVATIVE_RISK = False

# Independent authorization. Install no calendar, funding rates or account
# identity by inheriting the legacy GBPUSD trial.
ENABLE_MULTI_DEMO = False
MULTI_DEMO_AUTHORIZED_NAMESPACE = None
MULTI_DEMO_CLOCK = None
MULTI_DEMO_DEAL_CLOCK = None
MULTI_DEMO_ENTRY_GATE = None
MULTI_DEMO_SYMBOLS = {
    symbol: {"analyze": True, "entries": False, "calendar": None,
             "swap_snapshot": None, "duration_hours": None}
    for symbol in PAIRS
}

# La activación futura exige autorizar explícitamente el namespace nuevo y
# aportar evidencias de reloj de deals, sesión y carry para GBPUSD.
ENABLE_DEMO_TIME_LIMIT = False
DEMO_TIME_LIMIT_AUTHORIZED_NAMESPACE = None
DEMO_TIME_LIMIT_EVIDENCE = None
DEMO_TIME_LIMIT_NOW = None
# Este hash no contiene el login. Se cambiará únicamente al vincular una
# identidad DEMO verificada; los archivos preexistentes no se copian ni borran.
ACCOUNT_STATE_NAMESPACE = None


def account_state_namespace(server, login):
    material = f"{str(server).strip()}\0{int(login)}".encode("utf-8")
    return hashlib.sha256(material).hexdigest()[:20]


def _account_state_path(filename):
    namespace = str(ACCOUNT_STATE_NAMESPACE or "").strip().lower()
    if not namespace:
        return str(BASE_DIR / filename)
    if len(namespace) != 20 or any(char not in "0123456789abcdef" for char in namespace):
        raise ValueError("ACCOUNT_STATE_NAMESPACE inválido; estado no aislado")
    stem, extension = os.path.splitext(filename)
    prefix = "multi." if ENABLE_MULTI_DEMO else ""
    return str(BASE_DIR / f"{prefix}{stem}.acct-{namespace}{extension}")


STATE_FILENAMES = {
    "CONSERVATIVE_RISK_STATE_FILE": "conservative_risk_state.json",
    "DEMO_TIME_LIMIT_STATE_FILE": "demo_time_limit.sqlite3",
    "MULTI_DEMO_JOURNAL": "entry_attempts.sqlite3",
    "DEMO_TEST_STATE_FILE": "demo_test_state.json",
    "PENDING_ORDERS_FILE": "pending_orders.json",
    "SIGNAL_STATE_FILE": "signal_state.json",
    "RISK_STATE_FILE": "risk_state.json",
    "POSITION_RISK_STATE_FILE": "risk_data.json",
}
CONSERVATIVE_RISK_STATE_FILE = _account_state_path(STATE_FILENAMES["CONSERVATIVE_RISK_STATE_FILE"])
DEMO_TIME_LIMIT_STATE_FILE = _account_state_path(STATE_FILENAMES["DEMO_TIME_LIMIT_STATE_FILE"])
MULTI_DEMO_JOURNAL = _account_state_path(STATE_FILENAMES["MULTI_DEMO_JOURNAL"])
# Supuestos de investigación por EURUSD: 5 puntos adversos en entrada y SL.
# No son límites garantizados de ejecución. La protección sigue desactivada.
CONSERVATIVE_RISK_ENTRY_SLIPPAGE_POINTS = {"EURUSD": 5.0}
CONSERVATIVE_RISK_STOP_SLIPPAGE_POINTS = {"EURUSD": 5.0}
# La activación exige costes explícitos en moneda de cuenta: currency,
# commission_entry_per_lot, commission_exit_per_lot, fee_entry_per_lot,
# fee_exit_per_lot, swap_currency, swap_reserve_by_direction (BUY/SELL,
# USD/lote por todo el horizonte), swap_worst_case_debit_per_rollover_by_direction
# (USD/lote por rollover normal), swap_rollovers_covered (eventos),
# swap_rollover_units_covered (unidades con triple=3), swap_horizon_hours,
# calendario del bróker, swap_triple_rollover_included=True, fuente y timestamp.
# Tarifa pública verificada para EURUSD Standard/MT5: comisión y cargos de
# ejecución separados = 0; el spread ya llega en Bid/Ask. El registro es
# deliberadamente parcial: sin tasa swap debit-side ni máximo de permanencia,
# Conservative Risk rechazará EURUSD; los otros símbolos también quedan sin
# mapa económico. No se infieren costes desde el historial de operaciones.
CONSERVATIVE_RISK_EXECUTION_COSTS = {
    "EURUSD": {
        "currency": "USD",
        "commission_entry_per_lot": 0.0,
        "commission_exit_per_lot": 0.0,
        "fee_entry_per_lot": 0.0,
        "fee_exit_per_lot": 0.0,
        "execution_cost_source": (
            "IC Markets SC Standard MT5 pricing: commission-free; spread markup "
            "is included in Bid/Ask; https://www.icmarkets.sc/en/help-resources/help-centre"
        ),
        "execution_cost_as_of_utc": "2026-11-17T00:00:00+00:00",
    },
}

# Las órdenes automáticas requieren fijar ambos valores a los datos exactos
# de la cuenta elegida. No se imprimen en los logs.
# Solo para trazabilidad después de vincular otra cuenta. Nunca se autoriza por
# esta variable ni se leen/copían sus estados desde la cuenta nueva.
PREVIOUS_DEMO_ACCOUNT_LOGIN = None
EXPECTED_ACCOUNT_LOGIN = None
EXPECTED_SERVER = "ICMarketsSC-Demo"

# Límites conservadores y editables. El volumen se calcula desde el SL y la
# pérdida estimada por MT5; LOT_SIZE no se usa para dimensionar operaciones.
RISK_PER_TRADE_PCT = 0.25
MAX_TOTAL_RISK_PCT = 1.0
MAX_OPEN_POSITIONS = 3
DAILY_LOSS_LIMIT_PCT = 1.0
MAX_DEVIATION_POINTS = 20
BOT_MAGIC = 123467 if ENABLE_MULTI_DEMO else 123456

# Límite temporal de la primera prueba DEMO. El archivo de estado se conserva
# después de la operación para impedir una segunda entrada, incluso tras cerrar
# la posición o reiniciar Python.
DEMO_TEST_MAX_OPEN_POSITIONS = 1
DEMO_TEST_STATE_FILE = _account_state_path(STATE_FILENAMES["DEMO_TEST_STATE_FILE"])
PENDING_ORDERS_FILE = _account_state_path(STATE_FILENAMES["PENDING_ORDERS_FILE"])
SIGNAL_STATE_FILE = _account_state_path(STATE_FILENAMES["SIGNAL_STATE_FILE"])
RISK_STATE_FILE = _account_state_path(STATE_FILENAMES["RISK_STATE_FILE"])
POSITION_RISK_STATE_FILE = _account_state_path(STATE_FILENAMES["POSITION_RISK_STATE_FILE"])

USE_SESSION_FILTER = False


# ==========================================================
# CONFIGURACIÓN DE ENTRADA POR ACTIVO
# ==========================================================

STRATEGY_CONFIG = {

    # ==========================================================
    # EURUSD
    # ==========================================================
    "EURUSD": {

        "ADX_MIN": 25,

        "RSI_BUY_MIN": 55,
        "RSI_STRONG_BUY": 60,

        "RSI_SELL_MAX": 45,
        "RSI_STRONG_SELL": 40,

        "RSI_OVERBOUGHT": 70,
        "RSI_OVERSOLD": 25,

        "MIN_SCORE_DIFFERENCE": 3,

        "EMA_WEIGHT": 2,
        "RSI_WEIGHT": 2,
        "MACD_WEIGHT": 2,
        "PRICE_EMA_WEIGHT": 1,
        "CANDLE_WEIGHT": 1,

        "ATR_SL_MULTIPLIER": 1.5,
        "ATR_TP_MULTIPLIER": 3.0,

        "MAX_EMA_DISTANCE_ATR": 1.25,

        # ==================================================
        # GESTIÓN DE LA OPERACIÓN
        # ==================================================

        "BE_TRIGGER_R": 1.0,
        "BE_LOCK_R": 0.10,

        "TRAILING_TRIGGER_R": 1.50,
        "TRAILING_DISTANCE_R": 0.80,
        "TRAILING_MIN_STEP_R": 0.20,
    },


    # ==========================================================
    # GBPUSD
    # ==========================================================
    "GBPUSD": {

        "ADX_MIN": 25,

        "RSI_BUY_MIN": 55,
        "RSI_STRONG_BUY": 60,

        "RSI_SELL_MAX": 45,
        "RSI_STRONG_SELL": 40,

        "RSI_OVERBOUGHT": 70,
        "RSI_OVERSOLD": 25,

        "MIN_SCORE_DIFFERENCE": 3,

        "EMA_WEIGHT": 2,
        "RSI_WEIGHT": 2,
        "MACD_WEIGHT": 2,
        "PRICE_EMA_WEIGHT": 1,
        "CANDLE_WEIGHT": 1,

        "ATR_SL_MULTIPLIER": 1.5,
        "ATR_TP_MULTIPLIER": 3.0,

        "MAX_EMA_DISTANCE_ATR": 1.25,
        # ==================================================
        # GESTIÓN DE LA OPERACIÓN
        # ==================================================

        "BE_TRIGGER_R": 1.0,
        "BE_LOCK_R": 0.10,

        "TRAILING_TRIGGER_R": 1.50,
        "TRAILING_DISTANCE_R": 0.80,
        "TRAILING_MIN_STEP_R": 0.20,

    },


    # ==========================================================
    # USDJPY
    # ==========================================================
    "USDJPY": {

        "ADX_MIN": 27,

        "RSI_BUY_MIN": 55,
        "RSI_STRONG_BUY": 60,

        "RSI_SELL_MAX": 45,
        "RSI_STRONG_SELL": 40,

        "RSI_OVERBOUGHT": 70,
        "RSI_OVERSOLD": 25,

        "MIN_SCORE_DIFFERENCE": 4,

        "EMA_WEIGHT": 3,
        "RSI_WEIGHT": 1,
        "MACD_WEIGHT": 2,
        "PRICE_EMA_WEIGHT": 2,
        "CANDLE_WEIGHT": 1,

        "ATR_SL_MULTIPLIER": 1.5,
        "ATR_TP_MULTIPLIER": 3.0,

        "MAX_EMA_DISTANCE_ATR": 1.25,

        # ==================================================
        # GESTIÓN DE LA OPERACIÓN
        # ==================================================

        "BE_TRIGGER_R": 1.0,
        "BE_LOCK_R": 0.15,

        "TRAILING_TRIGGER_R": 1.75,
        "TRAILING_DISTANCE_R": 0.90,
        "TRAILING_MIN_STEP_R": 0.20,

    },


    # ==========================================================
    # XAUUSD
    # ==========================================================
   "XAUUSD": {
        "ADX_MIN": 30,

        "RSI_BUY_MIN": 55,
        "RSI_STRONG_BUY": 60,
        "RSI_SELL_MAX": 45,
        "RSI_STRONG_SELL": 40,

        "RSI_OVERBOUGHT": 70,
        "RSI_OVERSOLD": 25,

        "MIN_SCORE_DIFFERENCE": 4,

        "EMA_WEIGHT": 3,
        "RSI_WEIGHT": 1,
        "MACD_WEIGHT": 3,
        "PRICE_EMA_WEIGHT": 2,
        "CANDLE_WEIGHT": 1,

        "ATR_SL_MULTIPLIER": 1.5,
        "ATR_TP_MULTIPLIER": 3.0,

        "MAX_EMA_DISTANCE_ATR": 1.40,

        # ==============================
        # BREAK EVEN
        # ==============================
        "BE_TRIGGER_R": 0.80,
        "BE_LOCK_R": 0.30,

        # ==============================
        # TRAILING STOP
        # ==============================
        "TRAILING_TRIGGER_R": 1.20,
        "TRAILING_DISTANCE_R": 0.50,
        "TRAILING_MIN_STEP_R": 0.15,

    },


    # ==========================================================
    # BTCUSD
    # ==========================================================
    "BTCUSD": {

        "ADX_MIN": 25,

        "RSI_BUY_MIN": 55,
        "RSI_STRONG_BUY": 60,

        "RSI_SELL_MAX": 45,
        "RSI_STRONG_SELL": 40,

        "RSI_OVERBOUGHT": 70,
        "RSI_OVERSOLD": 25,

        "MIN_SCORE_DIFFERENCE": 3,

        "EMA_WEIGHT": 2,
        "RSI_WEIGHT": 2,
        "MACD_WEIGHT": 3,
        "PRICE_EMA_WEIGHT": 2,
        "CANDLE_WEIGHT": 1,

        "ATR_SL_MULTIPLIER": 1.5,
        "ATR_TP_MULTIPLIER": 3.0,

        "MAX_EMA_DISTANCE_ATR": 1.80,

        # ==================================================
        # GESTIÓN BTCUSD
        # ==================================================

        "BE_TRIGGER_R": 0.80,
        "BE_LOCK_R": 0.20,

        "TRAILING_TRIGGER_R": 1.75,
        "TRAILING_DISTANCE_R": 1.00,
        "TRAILING_MIN_STEP_R": 0.25,

        "COOLDOWN_MINUTES": 30,
    }


}

# ==========================================================
# GESTIÓN GENERAL FOREX
# ==========================================================

RISK_REWARD = 2


# ==========================================================
# SPREAD MÁXIMO
# ==========================================================

MAX_SPREAD = {
    "EURUSD": 0.00020,
    "GBPUSD": 0.00030,
    "USDJPY": 0.030,
    "XAUUSD": 0.50,
    "BTCUSD": 100.0,
}

