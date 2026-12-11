"""Dated GBPUSD sessions and rollover coverage for the supervised DEMO trial."""

import re
from datetime import datetime, timedelta


CALENDAR_MAX_AGE = timedelta(hours=24)
CLOSED_KINDS = ("daily_break", "weekend", "holiday", "exception")


class CalendarError(ValueError):
    pass


def calendar_utc(value):
    if isinstance(value, str):
        if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?(?:Z|\+00:00)", value):
            raise CalendarError("calendar_utc_format_invalid")
        value = datetime.fromisoformat(value[:-1] + "+00:00" if value.endswith("Z") else value)
    if not isinstance(value, datetime) or value.utcoffset() != timedelta(0):
        raise CalendarError("calendar_utc_required")
    return value


def load_dated_calendar(payload, now, *, server, symbol):
    if (not isinstance(payload, dict) or payload.get("server") != server or payload.get("symbol") != symbol
            or not isinstance(payload.get("source"), str) or not payload["source"].strip()):
        raise CalendarError("calendar_identity_or_source_unverified")
    begin, end, verified = (calendar_utc(payload.get(key)) for key in
                            ("valid_from_utc", "valid_until_utc", "verified_at_utc"))
    if not begin <= now < end or not verified <= now < verified + CALENDAR_MAX_AGE:
        raise CalendarError("calendar_stale_or_outside_coverage")
    periods = payload.get("periods_utc")
    if not isinstance(periods, list) or not periods:
        raise CalendarError("calendar_periods_required")
    normalized, cursor = [], begin
    for row in periods:
        if not isinstance(row, list) or len(row) != 3 or row[2] not in ("open", *CLOSED_KINDS):
            raise CalendarError("calendar_period_kind_invalid")
        start, stop = map(calendar_utc, row[:2])
        if start != cursor or not start < stop <= end:
            raise CalendarError("calendar_periods_gap_overlap_or_invalid")
        normalized.append([start.isoformat(), stop.isoformat(), row[2]])
        cursor = stop
    if cursor != end:
        raise CalendarError("calendar_periods_incomplete")

    events = payload.get("rollovers_utc")
    if not isinstance(events, list):
        raise CalendarError("calendar_rollovers_required")
    rollovers, last = [], None
    for row in events:
        if not isinstance(row, list) or len(row) != 2:
            raise CalendarError("calendar_rollover_invalid")
        at, units = calendar_utc(row[0]), row[1]
        if (not begin <= at < end or (last is not None and last >= at)
                or type(units) is not int or units < 1):
            raise CalendarError("calendar_rollover_invalid")
        rollovers.append([at.isoformat(), units])
        last = at
    return {
        "server": server, "symbol": symbol, "source": payload["source"],
        "valid_from_utc": begin.isoformat(), "valid_until_utc": end.isoformat(),
        "verified_at_utc": verified.isoformat(), "periods_utc": normalized, "rollovers_utc": rollovers,
    }


def calendar_until(calendar):
    return min(calendar_utc(calendar["valid_until_utc"]),
               calendar_utc(calendar["verified_at_utc"]) + CALENDAR_MAX_AGE)


def session_kind(calendar, now):
    if not calendar_utc(calendar["verified_at_utc"]) <= now < calendar_until(calendar):
        raise CalendarError("calendar_stale_or_outside_coverage")
    for left, right, kind in calendar["periods_utc"]:
        if calendar_utc(left) <= now < calendar_utc(right):
            return kind
    raise CalendarError("calendar_stale_or_outside_coverage")


def plan_position(calendar, now, horizon, fill_window, close_buffer):
    """Extend coverage to the next verified session if the exit may be delayed."""
    kind = session_kind(calendar, now)
    if kind != "open":
        raise CalendarError(f"entry_market_closed_{kind}")
    deadline = now + horizon
    funded_until = deadline + fill_window + close_buffer
    extra_unit = 0
    for start, end, kind in calendar["periods_utc"]:
        left, right = calendar_utc(start), calendar_utc(end)
        if left > funded_until:
            break
        if kind == "weekend" and right > now:
            raise CalendarError("weekend_exposure_not_covered")
        if kind != "open" and right > deadline:
            extra_unit = 1
            funded_until = max(funded_until, right + close_buffer)
    if session_kind(calendar, funded_until) != "open":
        raise CalendarError("position_reopen_not_verified")
    return funded_until, extra_unit


def dated_rollovers(events, start, end, *, include_start=False):
    selected = []
    for timestamp, units in events:
        when = calendar_utc(timestamp)
        if (start < when or (include_start and start == when)) and when <= end:
            selected.append({"utc": timestamp, "units": units})
    return {"event_count": len(selected), "weighted_units": sum(event["units"] for event in selected),
            "events": selected}
