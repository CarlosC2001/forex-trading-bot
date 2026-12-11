from datetime import timezone
from zoneinfo import ZoneInfo


LONDON = ZoneInfo("Europe/London")
NEW_YORK = ZoneInfo("America/New_York")


def is_trading_session(candle_time):
    """Return whether a candle overlaps configured London/New York hours.

    MT5 candle times are UTC. Naive timestamps are treated as UTC for
    compatibility with callers that construct their own DataFrames.
    """
    if candle_time.tzinfo is None:
        candle_time = candle_time.replace(tzinfo=timezone.utc)
    london_time = candle_time.astimezone(LONDON)
    new_york_time = candle_time.astimezone(NEW_YORK)
    return (
        8 <= london_time.hour < 17
        or 8 <= new_york_time.hour < 17
    )
