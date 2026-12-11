"""UTC-safe loaders and validators for MT5 rates and tick exports."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pandas as pd


M15_SECONDS = 15 * 60
RATE_COLUMNS = ("Open", "High", "Low", "Close")
TICK_COLUMNS = ("bid", "ask")


class MarketDataError(ValueError):
    """Raised when source data cannot support a deterministic simulation."""


def _utc_timestamp(value, *, epoch_unit: str | None = None) -> pd.Timestamp:
    if epoch_unit is not None:
        stamp = pd.to_datetime(value, unit=epoch_unit, utc=True, errors="coerce")
    else:
        stamp = pd.Timestamp(value)
        if stamp.tzinfo is None:
            raise MarketDataError(f"Timestamp without timezone: {value!r}")
        stamp = stamp.tz_convert("UTC")
    if pd.isna(stamp):
        raise MarketDataError(f"Invalid timestamp: {value!r}")
    return stamp


def _to_utc_index(values, *, epoch_unit: str | None = None) -> pd.DatetimeIndex:
    if epoch_unit is not None:
        converted = pd.to_datetime(values, unit=epoch_unit, utc=True, errors="coerce")
        if pd.isna(converted).any():
            raise MarketDataError("Invalid timestamp in epoch values.")
        return pd.DatetimeIndex(converted, name="time_utc")
    if isinstance(values, pd.DatetimeIndex):
        if values.tz is None:
            raise MarketDataError("Timestamp without timezone.")
        return values.tz_convert("UTC").rename("time_utc")
    if isinstance(values, pd.Series) and pd.api.types.is_datetime64_any_dtype(values.dtype):
        if values.dt.tz is None:
            raise MarketDataError("Timestamp without timezone.")
        return pd.DatetimeIndex(values.dt.tz_convert("UTC"), name="time_utc")
    # Keep the strict per-value timezone check for strings/object inputs. The
    # large historical tick loader uses numeric MT5 epochs and takes the fast
    # vectorized path above.
    converted = [_utc_timestamp(value, epoch_unit=None) for value in values]
    return pd.DatetimeIndex(converted, tz="UTC", name="time_utc")


def normalize_rates(frame: pd.DataFrame) -> pd.DataFrame:
    """Return validated M15 OHLC rates indexed by UTC bar-open time.

    MT5's Python rate APIs return UTC epoch timestamps. This loader therefore
    converts epochs directly to UTC and never applies a server/DST offset.
    CSV timestamps must carry an explicit timezone.
    """
    if not isinstance(frame, pd.DataFrame) or frame.empty:
        raise MarketDataError("M15 rates are empty.")
    result = frame.copy()
    if "time_utc" in result.columns:
        result.index = _to_utc_index(result.pop("time_utc"))
    elif "time" in result.columns:
        values = result.pop("time")
        unit = "s" if pd.api.types.is_numeric_dtype(values.dtype) else None
        result.index = _to_utc_index(values, epoch_unit=unit)
    elif isinstance(result.index, pd.DatetimeIndex):
        if result.index.tz is None:
            raise MarketDataError("Rates index must be timezone-aware.")
        result.index = result.index.tz_convert("UTC")
        result.index.name = "time_utc"
    else:
        raise MarketDataError("Rates need a time_utc, time, or timezone-aware index.")

    aliases = {
        "open": "Open",
        "high": "High",
        "low": "Low",
        "close": "Close",
        "tick_volume": "Volume",
        "real_volume": "RealVolume",
        "spread": "SpreadPoints",
    }
    result.rename(columns={key: value for key, value in aliases.items() if key in result.columns}, inplace=True)
    missing = set(RATE_COLUMNS).difference(result.columns)
    if missing:
        raise MarketDataError(f"Missing OHLC columns: {', '.join(sorted(missing))}")

    result = result.sort_index(kind="stable")
    if result.index.has_duplicates:
        raise MarketDataError("Duplicate M15 bar-open timestamps.")
    if any(ts.second != 0 or ts.microsecond != 0 or ts.minute % 15 for ts in result.index):
        raise MarketDataError("M15 timestamps are not aligned to 15-minute UTC boundaries.")
    for column in RATE_COLUMNS:
        result[column] = pd.to_numeric(result[column], errors="coerce")
    if result[list(RATE_COLUMNS)].isna().any().any():
        raise MarketDataError("OHLC contains missing or non-numeric values.")
    if (result[list(RATE_COLUMNS)] <= 0).any().any():
        raise MarketDataError("OHLC prices must be positive.")
    if (result["High"] < result[["Open", "Close", "Low"]].max(axis=1)).any():
        raise MarketDataError("Invalid OHLC: High is below another price.")
    if (result["Low"] > result[["Open", "Close", "High"]].min(axis=1)).any():
        raise MarketDataError("Invalid OHLC: Low is above another price.")
    return result


def normalize_ticks(frame: pd.DataFrame) -> pd.DataFrame:
    """Return validated bid/ask ticks in chronological UTC order."""
    if not isinstance(frame, pd.DataFrame) or frame.empty:
        raise MarketDataError("Tick data are empty.")
    # The continuous replay reuses one already-normalized, sorted dataframe in
    # each slippage scenario. Validate it in place without allocating another
    # copy or sorting millions of rows repeatedly.
    if (
        "time_utc" in frame.columns
        and pd.api.types.is_datetime64_any_dtype(frame["time_utc"].dtype)
        and frame["time_utc"].dt.tz is not None
        and str(frame["time_utc"].dt.tz) == "UTC"
        and frame["time_utc"].is_monotonic_increasing
        and set(TICK_COLUMNS).issubset(frame.columns)
        and all(pd.api.types.is_numeric_dtype(frame[column].dtype) for column in TICK_COLUMNS)
    ):
        if frame["bid"].isna().any() or frame["ask"].isna().any():
            raise MarketDataError("Bid/ask contains missing or non-numeric values.")
        if (frame["bid"] <= 0).any() or (frame["ask"] <= 0).any():
            raise MarketDataError("Bid and ask must be positive.")
        if (frame["ask"] < frame["bid"]).any():
            raise MarketDataError("Ask is below bid.")
        return frame
    result = frame.copy()
    if "time_utc" in result.columns:
        result["time_utc"] = _to_utc_index(result.pop("time_utc"))
    elif "time_msc" in result.columns:
        result["time_utc"] = _to_utc_index(result.pop("time_msc"), epoch_unit="ms")
    elif "time" in result.columns:
        values = result.pop("time")
        unit = "s" if pd.api.types.is_numeric_dtype(values.dtype) else None
        result["time_utc"] = _to_utc_index(values, epoch_unit=unit)
    elif isinstance(result.index, pd.DatetimeIndex):
        if result.index.tz is None:
            raise MarketDataError("Tick index must be timezone-aware.")
        result["time_utc"] = result.index.tz_convert("UTC")
    else:
        raise MarketDataError("Ticks need time_utc, time_msc, time, or a timezone-aware index.")

    missing = set(TICK_COLUMNS).difference(result.columns)
    if missing:
        raise MarketDataError(f"Missing tick columns: {', '.join(sorted(missing))}")
    for column in TICK_COLUMNS:
        result[column] = pd.to_numeric(result[column], errors="coerce")
    if result[list(TICK_COLUMNS)].isna().any().any():
        raise MarketDataError("Bid/ask contains missing or non-numeric values.")
    if (result["bid"] <= 0).any() or (result["ask"] <= 0).any():
        raise MarketDataError("Bid and ask must be positive.")
    if (result["ask"] < result["bid"]).any():
        raise MarketDataError("Ask is below bid.")
    if not result["time_utc"].is_monotonic_increasing:
        result = result.sort_values("time_utc", kind="stable")
    result = result.reset_index(drop=True)
    return result


def rates_from_mt5(rates) -> pd.DataFrame:
    """Normalize a structured array returned by copy_rates_*."""
    if rates is None:
        raise MarketDataError("MT5 returned None for rates.")
    return normalize_rates(pd.DataFrame(rates))


def ticks_from_mt5(ticks) -> pd.DataFrame:
    """Normalize a structured array returned by copy_ticks_*."""
    if ticks is None:
        raise MarketDataError("MT5 returned None for ticks.")
    return normalize_ticks(pd.DataFrame(ticks))


def load_rates_csv(path: str | Path) -> pd.DataFrame:
    return normalize_rates(pd.read_csv(path))


def load_ticks_csv(path: str | Path) -> pd.DataFrame:
    return normalize_ticks(pd.read_csv(path))


def coverage(frame: pd.DataFrame, *, time_column: str | None = None) -> dict:
    """Summarize observed bounds without claiming continuity between them."""
    if frame.empty:
        return {"count": 0, "first_utc": None, "last_utc": None}
    if time_column:
        values = pd.DatetimeIndex(frame[time_column])
    elif isinstance(frame.index, pd.DatetimeIndex):
        values = frame.index
    else:
        values = pd.DatetimeIndex(frame["time_utc"])
    if values.tz is None:
        raise MarketDataError("Coverage timestamps must be timezone-aware.")
    values = values.tz_convert("UTC")
    return {
        "count": int(len(frame)),
        "first_utc": values.min().isoformat(),
        "last_utc": values.max().isoformat(),
    }


def utc_datetime(value: datetime | pd.Timestamp) -> datetime:
    """Normalize an aware Python/pandas datetime to an aware UTC datetime."""
    stamp = pd.Timestamp(value)
    if stamp.tzinfo is None:
        raise MarketDataError("Datetime must be timezone-aware.")
    return stamp.tz_convert("UTC").to_pydatetime()

