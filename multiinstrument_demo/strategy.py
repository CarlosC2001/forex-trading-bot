import logging
import math

from config import STRATEGY_CONFIG, USE_SESSION_FILTER
from session_filter import is_trading_session


logger = logging.getLogger(__name__)
REQUIRED_COLUMNS = (
    "Open", "Close", "adx", "rsi", "ema20", "ema50",
    "macd", "macd_signal", "atr",
)


def _reject(pair, reason):
    logger.info("%s: señal descartada: %s", pair, reason)
    return None


def generate_signal(df, pair, *, diagnostic=None):
    if diagnostic is not None:
        diagnostic.clear()
        diagnostic.update(symbol=pair, filters=[], reason=None)

    def check(name, accepted, **details):
        if diagnostic is not None:
            diagnostic["filters"].append({
                "name": name, "status": "passed" if accepted else "rejected", **details,
            })
        return accepted

    def reject(reason):
        if diagnostic is not None:
            diagnostic["reason"] = reason
        return _reject(pair, reason)

    config = STRATEGY_CONFIG.get(pair)
    if not check("symbol_configuration", config is not None):
        return reject("no existe configuración")
    if not check("closed_bar_input", df is not None and hasattr(df, "iloc") and len(df) >= 4):
        return reject("datos insuficientes para dos velas cerradas")
    missing = set(REQUIRED_COLUMNS).difference(df.columns)
    if not check("required_columns", not missing, missing=sorted(missing)):
        return reject(f"faltan columnas: {', '.join(sorted(missing))}")

    # MT5 incluye al final la vela que todavía se está formando. La señal usa
    # la anterior y compara el MACD con la vela cerrada precedente.
    last = df.iloc[-2]
    previous = df.iloc[-3]
    if diagnostic is not None:
        diagnostic["closed_bar_open"] = str(df.index[-2])
    try:
        values = {
            name: float(last[name])
            for name in REQUIRED_COLUMNS
        }
        macd_previous = float(previous["macd"])
    except (TypeError, ValueError, KeyError, OverflowError):
        check("numeric_inputs", False)
        return reject("indicadores u OHLC no numéricos")
    check("numeric_inputs", True)
    if not check("finite_inputs", all(math.isfinite(value) for value in (*values.values(), macd_previous))):
        return reject("NaN o valor infinito en OHLC/indicadores")
    if diagnostic is not None:
        diagnostic["inputs"] = {**values, "macd_previous": macd_previous}

    adx = values["adx"]
    rsi = values["rsi"]
    atr = values["atr"]
    close = values["Close"]
    open_price = values["Open"]
    ema20 = values["ema20"]
    ema50 = values["ema50"]
    macd = values["macd"]
    macd_signal = values["macd_signal"]

    if not check("positive_prices_and_atr", atr > 0 and min(close, open_price, ema20, ema50) > 0, atr=atr):
        return reject("precio o ATR no positivo")
    if not check("valid_rsi", 0 <= rsi <= 100, value=rsi):
        return reject("RSI fuera del rango 0-100")
    if USE_SESSION_FILTER:
        if not check("session", is_trading_session(df.index[-2])):
            return reject("fuera de la sesión configurada")
    elif diagnostic is not None:
        diagnostic["filters"].append({"name": "session", "status": "disabled"})

    adx_min = config["ADX_MIN"]
    if not check("minimum_adx", not adx < adx_min, value=adx, minimum=adx_min):
        return reject(f"ADX {adx:.2f} menor al mínimo {adx_min}")
    if not check("rsi_ceiling", not rsi > config["RSI_OVERBOUGHT"], value=rsi, maximum=config["RSI_OVERBOUGHT"]):
        return reject(f"RSI {rsi:.2f} en zona de sobrecompra")
    if not check("rsi_floor", not rsi < config["RSI_OVERSOLD"], value=rsi, minimum=config["RSI_OVERSOLD"]):
        return reject(f"RSI {rsi:.2f} en zona de sobreventa")

    ema_distance_atr = (close - ema20) / atr
    max_distance = config["MAX_EMA_DISTANCE_ATR"]
    if not check("ema20_distance_in_atr", not abs(ema_distance_atr) > max_distance,
                 value=ema_distance_atr if math.isfinite(ema_distance_atr) else None, maximum=max_distance):
        return reject(f"precio a {ema_distance_atr:.2f} ATR de EMA20 (máximo {max_distance:.2f})")

    score_buy = 0
    score_sell = 0
    reasons_buy = []
    reasons_sell = []

    if ema20 > ema50:
        score_buy += config["EMA_WEIGHT"]
        reasons_buy.append(f"EMA20 > EMA50 (+{config['EMA_WEIGHT']})")
    elif ema20 < ema50:
        score_sell += config["EMA_WEIGHT"]
        reasons_sell.append(f"EMA20 < EMA50 (+{config['EMA_WEIGHT']})")

    if rsi >= config["RSI_STRONG_BUY"]:
        score_buy += config["RSI_WEIGHT"]
        reasons_buy.append(f"RSI fuerte (+{config['RSI_WEIGHT']})")
    elif rsi >= config["RSI_BUY_MIN"]:
        points = max(1, config["RSI_WEIGHT"] // 2)
        score_buy += points
        reasons_buy.append(f"RSI alcista (+{points})")

    if rsi <= config["RSI_STRONG_SELL"]:
        score_sell += config["RSI_WEIGHT"]
        reasons_sell.append(f"RSI fuerte (+{config['RSI_WEIGHT']})")
    elif rsi <= config["RSI_SELL_MAX"]:
        points = max(1, config["RSI_WEIGHT"] // 2)
        score_sell += points
        reasons_sell.append(f"RSI bajista (+{points})")

    macd_bullish = macd > macd_signal
    macd_bearish = macd < macd_signal
    macd_rising = macd > macd_previous
    macd_falling = macd < macd_previous
    if macd_bullish:
        score_buy += config["MACD_WEIGHT"]
        reasons_buy.append(f"MACD alcista (+{config['MACD_WEIGHT']})")
        if not macd_rising:
            score_buy -= 1
            reasons_buy.append("MACD perdiendo impulso (-1)")
    elif macd_bearish:
        score_sell += config["MACD_WEIGHT"]
        reasons_sell.append(f"MACD bajista (+{config['MACD_WEIGHT']})")
        if not macd_falling:
            score_sell -= 1
            reasons_sell.append("MACD perdiendo impulso (-1)")

    if close > ema20:
        score_buy += config["PRICE_EMA_WEIGHT"]
        reasons_buy.append(f"precio > EMA20 (+{config['PRICE_EMA_WEIGHT']})")
    elif close < ema20:
        score_sell += config["PRICE_EMA_WEIGHT"]
        reasons_sell.append(f"precio < EMA20 (+{config['PRICE_EMA_WEIGHT']})")

    if close > open_price:
        score_buy += config["CANDLE_WEIGHT"]
        reasons_buy.append(f"vela alcista (+{config['CANDLE_WEIGHT']})")
    elif close < open_price:
        score_sell += config["CANDLE_WEIGHT"]
        reasons_sell.append(f"vela bajista (+{config['CANDLE_WEIGHT']})")

    difference = abs(score_buy - score_sell)
    minimum_difference = config["MIN_SCORE_DIFFERENCE"]
    if diagnostic is not None:
        diagnostic["scoring"] = {"buy": score_buy, "sell": score_sell,
                                 "buy_conditions": reasons_buy, "sell_conditions": reasons_sell}
    if not check("score_difference", not difference < minimum_difference,
                 value=difference, minimum=minimum_difference):
        return reject(
            f"diferencia de puntuación insuficiente ({difference} < {minimum_difference}; BUY={score_buy}, SELL={score_sell})"
        )

    if score_buy > score_sell:
        if not check("macd_direction", macd_bullish, direction="BUY", value=macd, reference=macd_signal):
            return reject("BUY descartado: MACD no confirma dirección alcista")
        if not check("macd_momentum", macd_rising, direction="BUY", value=macd, previous=macd_previous):
            return reject("BUY descartado: MACD no está aumentando")
        direction = "BUY"
        score = score_buy
        reasons = reasons_buy
        sl = close - atr * config["ATR_SL_MULTIPLIER"]
        tp = close + atr * config["ATR_TP_MULTIPLIER"]
    elif score_sell > score_buy:
        if not check("macd_direction", macd_bearish, direction="SELL", value=macd, reference=macd_signal):
            return reject("SELL descartado: MACD no confirma dirección bajista")
        if not check("macd_momentum", macd_falling, direction="SELL", value=macd, previous=macd_previous):
            return reject("SELL descartado: MACD no está disminuyendo")
        direction = "SELL"
        score = score_sell
        reasons = reasons_sell
        sl = close + atr * config["ATR_SL_MULTIPLIER"]
        tp = close - atr * config["ATR_TP_MULTIPLIER"]
    else:
        check("direction", False)
        return reject("puntuaciones BUY y SELL iguales")

    if not check("positive_sl_tp", all(math.isfinite(value) and value > 0 for value in (sl, tp))):
        return reject("SL o TP calculado inválido")

    logger.info(
        "%s %s | score BUY=%d SELL=%d | ADX=%.2f RSI=%.2f | vela=%s",
        pair, direction, score_buy, score_sell, adx, rsi, df.index[-2],
    )
    return {
        "signal": direction,
        "entry": close,
        "sl": sl,
        "tp": tp,
        "confidence": min(95, 50 + score * 5),
        "score": score,
        "score_buy": score_buy,
        "score_sell": score_sell,
        "score_difference": difference,
        "adx": round(adx, 2),
        "rsi": round(rsi, 2),
        "ema20": ema20,
        "ema50": ema50,
        "macd": macd,
        "macd_signal": macd_signal,
        "atr": atr,
        "distancia_ema20": close - ema20,
        "reasons": reasons,
    }
