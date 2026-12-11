import numpy as np
import pandas as pd
import ta


OHLC_COLUMNS = ("Open", "High", "Low", "Close")


def add_indicators(df):
    if df is None or not isinstance(df, pd.DataFrame):
        raise TypeError("df debe ser un DataFrame de pandas")
    missing = set(OHLC_COLUMNS).difference(df.columns)
    if missing:
        raise ValueError(f"Faltan columnas OHLC: {', '.join(sorted(missing))}")
    if len(df) < 50:
        raise ValueError("Se requieren al menos 50 velas para EMA50")

    result = df.copy()
    for column in OHLC_COLUMNS:
        result[column] = pd.to_numeric(result[column], errors="coerce")
    if not np.isfinite(result[list(OHLC_COLUMNS)].to_numpy(dtype=float)).all():
        raise ValueError("OHLC contiene NaN o valores infinitos")
    if (result[list(OHLC_COLUMNS)] <= 0).any().any():
        raise ValueError("OHLC debe contener precios positivos")
    if (result["High"] < result[["Open", "Close", "Low"]].max(axis=1)).any():
        raise ValueError("OHLC inválido: High por debajo de otro precio")
    if (result["Low"] > result[["Open", "Close", "High"]].min(axis=1)).any():
        raise ValueError("OHLC inválido: Low por encima de otro precio")

    close = result["Close"]
    result["ema20"] = ta.trend.EMAIndicator(close, window=20).ema_indicator()
    result["ema50"] = ta.trend.EMAIndicator(close, window=50).ema_indicator()
    result["rsi"] = ta.momentum.RSIIndicator(close, window=14).rsi()
    result["adx"] = ta.trend.ADXIndicator(
        high=result["High"], low=result["Low"], close=close, window=14
    ).adx()
    macd = ta.trend.MACD(close)
    result["macd"] = macd.macd()
    result["macd_signal"] = macd.macd_signal()
    result["atr"] = ta.volatility.AverageTrueRange(
        high=result["High"], low=result["Low"], close=close, window=14
    ).average_true_range()
    return result
