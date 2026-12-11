"""Build a dated MT5-session calendar from explicitly attested wall-clock data.

This module deliberately does not infer a broker schedule, a DST transition, a
holiday exception or a rollover multiplier.  Callers must provide every dated
period and rollover in MT5 server time together with the offset observed for
that coverage.  The output has the exact schema consumed by ``demo_sessions``.
It does not write a profile and it does not authorize an entry.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from demo_sessions import calendar_utc, load_dated_calendar


UTC = timezone.utc
SERVER_OFFSETS = frozenset((2, 3))


def _server_wall_to_utc(value, offset_hours):
    """Convert a *dated* MT5 server wall time using an explicitly observed offset."""
    if type(offset_hours) is not int or offset_hours not in SERVER_OFFSETS:
        raise ValueError("server_offset_not_explicitly_verified")
    if not isinstance(value, str):
        raise ValueError("server_wall_time_required")
    try:
        wall = datetime.fromisoformat(value)
    except ValueError as exc:
        raise ValueError("server_wall_time_invalid") from exc
    if wall.tzinfo is not None:
        raise ValueError("server_wall_time_must_not_embed_an_offset")
    return (wall - timedelta(hours=offset_hours)).replace(tzinfo=UTC)


def build_dated_calendar(*, server, symbol, source, verified_at_utc,
                         valid_from_server, valid_until_server, offset_hours,
                         periods_server, rollovers_server, verify_at_utc):
    """Return a parser-validated calendar from explicit per-date server records.

    ``periods_server`` is an iterable of ``(start, end, kind)`` and
    ``rollovers_server`` is an iterable of ``(at, units)``.  The builder keeps
    the evidence source as supplied, converts only the stated dates, and runs
    the production parser before returning.  It cannot make incomplete or
    stale evidence usable.
    """
    if not isinstance(server, str) or not server.strip() or not isinstance(symbol, str) or not symbol.strip():
        raise ValueError("calendar_identity_required")
    if not isinstance(source, str) or not source.strip():
        raise ValueError("calendar_source_required")
    verified = calendar_utc(verified_at_utc)
    payload = {
        "server": server,
        "symbol": symbol,
        "source": source,
        "verified_at_utc": verified.isoformat(),
        "valid_from_utc": _server_wall_to_utc(valid_from_server, offset_hours).isoformat(),
        "valid_until_utc": _server_wall_to_utc(valid_until_server, offset_hours).isoformat(),
        "periods_utc": [
            [_server_wall_to_utc(start, offset_hours).isoformat(),
             _server_wall_to_utc(end, offset_hours).isoformat(), kind]
            for start, end, kind in periods_server
        ],
        "rollovers_utc": [
            [_server_wall_to_utc(at, offset_hours).isoformat(), units]
            for at, units in rollovers_server
        ],
    }
    # Reuse the operational validator. This also rejects gaps, stale evidence,
    # unknown period kinds and out-of-window rollovers before a profile can use it.
    return load_dated_calendar(payload, calendar_utc(verify_at_utc), server=server, symbol=symbol)
