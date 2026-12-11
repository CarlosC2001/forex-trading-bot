from config import (
    STRATEGY_CONFIG,
    USE_SESSION_FILTER
)

from session_filter import is_trading_session


def generate_signal(df, pair):

    last = df.iloc[-2]
    # ==========================================================
    # VERIFICAR CONFIGURACIÓN
    # ==========================================================

    if pair not in STRATEGY_CONFIG:

        print(
            f"{pair}: no existe configuración de estrategia"
        )

        return None

    config = STRATEGY_CONFIG[pair]

    # ==========================================================
    # ÚLTIMA VELA CERRADA
    # ==========================================================

    print(
        f"ADX={last['adx']:.2f} "
        f"RSI={last['rsi']:.2f} "
        f"EMA20={last['ema20']:.5f} "
        f"EMA50={last['ema50']:.5f}"
    )

    print(f"ACTIVO: {pair}")
    print(f"Hora vela: {df.index[-2]}")

    # ==========================================================
    # SESIÓN
    # ==========================================================

    if USE_SESSION_FILTER:

        if not is_trading_session(df.index[-2]):

            print(
                f"{pair}: fuera de sesión"
            )

            return None

    # ==========================================================
    # PARÁMETROS INDIVIDUALES
    # ==========================================================

    adx_min = config["ADX_MIN"]

    rsi_buy_min = config["RSI_BUY_MIN"]
    rsi_strong_buy = config["RSI_STRONG_BUY"]

    rsi_sell_max = config["RSI_SELL_MAX"]
    rsi_strong_sell = config["RSI_STRONG_SELL"]

    rsi_overbought = config["RSI_OVERBOUGHT"]
    rsi_oversold = config["RSI_OVERSOLD"]

    min_score_difference = config["MIN_SCORE_DIFFERENCE"]

    atr_sl_multiplier = config["ATR_SL_MULTIPLIER"]
    atr_tp_multiplier = config["ATR_TP_MULTIPLIER"]

    # ==========================================================
    # PESOS INDIVIDUALES
    # ==========================================================

    ema_weight = config["EMA_WEIGHT"]
    rsi_weight = config["RSI_WEIGHT"]
    macd_weight = config["MACD_WEIGHT"]
    price_ema_weight = config["PRICE_EMA_WEIGHT"]
    candle_weight = config["CANDLE_WEIGHT"]

    # ==========================================================
    # FILTRO ADX
    # ==========================================================

    if last["adx"] < adx_min:

        print(
            f"{pair}: ADX demasiado bajo "
            f"({last['adx']:.2f} < {adx_min})"
        )

        return None

    # ==========================================================
    # FILTRO RSI EXTREMO
    # ==========================================================

    if last["rsi"] > rsi_overbought:

        print(
            f"{pair}: RSI demasiado alto "
            f"({last['rsi']:.2f})"
        )

        return None

    if last["rsi"] < rsi_oversold:

        print(
            f"{pair}: RSI demasiado bajo "
            f"({last['rsi']:.2f})"
        )

        return None

    # ==========================================================
    # SCORE
    # ==========================================================

    score_buy = 0
    score_sell = 0

    reasons_buy = []
    reasons_sell = []

    # ==========================================================
    # EMA20 / EMA50
    # ==========================================================

    if last["ema20"] > last["ema50"]:

        score_buy += ema_weight

        reasons_buy.append(
            f"EMA20 > EMA50 (+{ema_weight})"
        )

    elif last["ema20"] < last["ema50"]:

        score_sell += ema_weight

        reasons_sell.append(
            f"EMA20 < EMA50 (+{ema_weight})"
        )

    # ==========================================================
    # RSI
    # ==========================================================

    if last["rsi"] >= rsi_strong_buy:

        score_buy += rsi_weight

        reasons_buy.append(
            f"RSI fuerte (+{rsi_weight})"
        )

    elif last["rsi"] >= rsi_buy_min:

        score_buy += max(1, rsi_weight // 2)

        reasons_buy.append(
            "RSI alcista"
        )

    if last["rsi"] <= rsi_strong_sell:

        score_sell += rsi_weight

        reasons_sell.append(
            f"RSI fuerte (+{rsi_weight})"
        )

    elif last["rsi"] <= rsi_sell_max:

        score_sell += max(1, rsi_weight // 2)

        reasons_sell.append(
            "RSI bajista"
        )

    # ==========================================================
    # MACD
    # ==========================================================

    if last["macd"] > last["macd_signal"]:

        score_buy += macd_weight

        reasons_buy.append(
            f"MACD alcista (+{macd_weight})"
        )

    elif last["macd"] < last["macd_signal"]:

        score_sell += macd_weight

        reasons_sell.append(
            f"MACD bajista (+{macd_weight})"
        )

    # ==========================================================
    # PRECIO VS EMA20
    # ==========================================================

    if last["Close"] > last["ema20"]:

        score_buy += price_ema_weight

        reasons_buy.append(
            f"Precio > EMA20 (+{price_ema_weight})"
        )

    elif last["Close"] < last["ema20"]:

        score_sell += price_ema_weight

        reasons_sell.append(
            f"Precio < EMA20 (+{price_ema_weight})"
        )

    # ==========================================================
    # DIRECCIÓN DE LA VELA
    # ==========================================================

    if last["Close"] > last["Open"]:

        score_buy += candle_weight

        reasons_buy.append(
            f"Vela alcista (+{candle_weight})"
        )

    elif last["Close"] < last["Open"]:

        score_sell += candle_weight

        reasons_sell.append(
            f"Vela bajista (+{candle_weight})"
        )

    # ==========================================================
    # MOSTRAR SCORE
    # ==========================================================

    print(
        f"{pair} SCORE BUY: {score_buy}"
    )

    print(
        f"{pair} SCORE SELL: {score_sell}"
    )

    print(
        f"{pair} DIFERENCIA: "
        f"{abs(score_buy - score_sell)}"
    )

    print(
        f"{pair} DIFERENCIA MÍNIMA: "
        f"{min_score_difference}"
    )

    # ==========================================================
    # DIFERENCIA MÍNIMA
    # ==========================================================

    if abs(score_buy - score_sell) < min_score_difference:

        print(
            f"{pair}: diferencia de score insuficiente"
        )

        return None

    # ==========================================================
    # ATR
    # ==========================================================

    atr = float(last["atr"])

    if atr <= 0:

        print(
            f"{pair}: ATR inválido"
        )

        return None

    entry = float(last["Close"])

    # ==========================================================
    # BUY
    # ==========================================================

    if score_buy > score_sell:

        sl = (
            entry
            - (atr * atr_sl_multiplier)
        )

        tp = (
            entry
            + (atr * atr_tp_multiplier)
        )

        confidence = min(
            95,
            50 + (score_buy * 5)
        )

        return {

            "signal": "BUY",

            "entry": round(
                entry,
                5
            ),

            "sl": round(
                sl,
                5
            ),

            "tp": round(
                tp,
                5
            ),

            "confidence": confidence,

            "score": score_buy,

            "adx": round(
                float(last["adx"]),
                2
            ),

            "rsi": round(
                float(last["rsi"]),
                2
            ),

            "reasons": reasons_buy
        }

    # ==========================================================
    # SELL
    # ==========================================================

    if score_sell > score_buy:

        sl = (
            entry
            + (atr * atr_sl_multiplier)
        )

        tp = (
            entry
            - (atr * atr_tp_multiplier)
        )

        confidence = min(
            95,
            50 + (score_sell * 5)
        )

        return {

            "signal": "SELL",

            "entry": round(
                entry,
                5
            ),

            "sl": round(
                sl,
                5
            ),

            "tp": round(
                tp,
                5
            ),

            "confidence": confidence,

            "score": score_sell,

            "adx": round(
                float(last["adx"]),
                2
            ),

            "rsi": round(
                float(last["rsi"]),
                2
            ),

            "reasons": reasons_sell
        }

    return None