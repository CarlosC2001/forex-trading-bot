"""Dated clock evidence for history_deals_get. No tick-derived defaults."""

import math
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from demo_sessions import calendar_utc

UTC = timezone.utc
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
OFFSETS = (0, 2, 3)
MAX_EVIDENCE_AGE = timedelta(hours=24)


def raw_deal_time(deal):
    seconds, millis = getattr(deal, "time", None), getattr(deal, "time_msc", None)
    if type(seconds) is not int or type(millis) is not int or millis <= 0 or millis // 1000 != seconds:
        raise ValueError("time y time_msc del deal son incoherentes")
    try:
        return EPOCH + timedelta(milliseconds=millis)
    except OverflowError as exc:
        raise ValueError("epoch del deal fuera de rango") from exc


def _source(value):
    return isinstance(value, str) and bool(value.strip())


@dataclass(frozen=True)
class Segment:
    start: datetime
    end: datetime
    query: timedelta
    raw: timedelta


class HistoryClock:
    def __init__(self, evidence, checked_at, *, server, namespace):
        checked_at = calendar_utc(checked_at)
        if evidence is None:
            raise ValueError("semántica horaria del historial sin cobertura verificada (deal_clock ausente)")
        if (not isinstance(evidence, dict) or type(evidence.get("version")) is not int
                or evidence["version"] != 1 or evidence.get("server") != server
                or not namespace or evidence.get("authorized_namespace") != namespace):
            raise ValueError("evidencia del reloj de deals incompatible con la cuenta o el esquema")
        verified = calendar_utc(evidence.get("verified_at_utc"))
        expires = calendar_utc(evidence.get("expires_at_utc"))
        if not verified <= checked_at < expires <= verified + MAX_EVIDENCE_AGE:
            raise ValueError("referencia del reloj de deals caducada, futura o sin vigencia")
        reference = evidence.get("utc_reference")
        if not isinstance(reference, dict) or not _source(reference.get("source")):
            raise ValueError("falta la referencia UTC independiente de deals")
        reported = calendar_utc(reference.get("observed_at_utc"))
        rtt = reference.get("round_trip_seconds")
        if (abs((verified - reported).total_seconds()) > 5 or type(rtt) not in (int, float)
                or not math.isfinite(rtt) or not 0 <= rtt <= 0.5):
            raise ValueError("referencia UTC independiente incoherente")
        spans = evidence.get("segments")
        if not isinstance(spans, list) or not spans:
            raise ValueError("faltan intervalos de reloj verificados")
        self.spans = []
        for row in spans:
            if not isinstance(row, dict) or not all(_source(row.get(key)) for key in ("query_source", "deal_source")):
                raise ValueError("falta evidencia separada para límites de consulta y epochs")
            start = calendar_utc(row.get("valid_from_utc"))
            end = calendar_utc(row.get("valid_until_utc"))
            query, raw = row.get("query_offset_hours"), row.get("deal_offset_hours")
            if (start >= end or start.microsecond or end.microsecond
                    or any(type(value) is not int or value not in OFFSETS for value in (query, raw))
                    or (self.spans and self.spans[-1].end > start)):
                raise ValueError("intervalo del reloj de deals incoherente o solapado en UTC")
            self.spans.append(Segment(start, end, timedelta(hours=query), timedelta(hours=raw)))
        self.expires = expires

    def normalize(self, deal):
        encoded = raw_deal_time(deal)
        candidates = [encoded - span.raw for span in self.spans
                      if span.start + span.raw <= encoded < span.end + span.raw]
        if len(candidates) != 1:
            raise ValueError("epoch de deal ambiguo o fuera de cobertura UTC verificada")
        return candidates[0]

    def windows(self, start, end):
        """Inclusive UTC bounds with explicit coverage, including the final instant."""
        start, end = calendar_utc(start), calendar_utc(end)
        if end < start or end >= self.expires:
            raise ValueError("ventana de deals inválida o fuera de vigencia")
        cursor = start
        result = []
        for span in self.spans:
            if span.end <= cursor:
                continue
            if span.start > cursor:
                break
            right = min(end, span.end - timedelta(microseconds=1))
            for other in self.spans:
                if other is span:
                    continue
                for left_offset, other_offset in ((span.raw, other.raw), (span.query, other.query)):
                    if (cursor + left_offset < other.end + other_offset
                            and right + left_offset >= other.start + other_offset):
                        raise ValueError("ventana de deals ambigua por retroceso del reloj")
            result.append((cursor, right, span))
            if right == end:
                return result
            cursor = span.end
        raise ValueError("ventana de deals sin cobertura UTC continua")

    def trading_deals(self, api, start, end):
        non_trading = {api.DEAL_TYPE_BALANCE, api.DEAL_TYPE_CREDIT, api.DEAL_TYPE_BONUS}
        seen = {}
        for left, right, span in self.windows(start, end):
            # MT5 receives whole seconds. Include the endpoint second and
            # filter individual deals against the verified UTC window.
            first_second = left.replace(microsecond=0)
            last_second = right.replace(microsecond=0)
            begin = first_second + span.query
            finish = last_second + timedelta(seconds=1) + span.query
            deals = api.history_deals_get(begin, finish)
            if deals is None:
                raise ValueError("no se pudo verificar el P/L diario en el historial MT5")
            for deal in deals:
                if deal.type in non_trading:
                    continue
                utc = self.normalize(deal)
                if not first_second <= utc < last_second + timedelta(seconds=2):
                    raise ValueError("history_deals_get devolvió un deal fuera de la ventana comprobada")
                if not left <= utc <= right:
                    continue
                fields = (utc, deal.type, deal.profit, deal.commission, deal.swap, deal.fee)
                if deal.ticket in seen and seen[deal.ticket] != fields:
                    raise ValueError("historial de deals contradictorio para el mismo ticket")
                if deal.ticket not in seen:
                    seen[deal.ticket] = fields
                    yield deal


def measure_offsets(api, opening_deal, utc_before, utc_after, *, read_clock):
    """Measure two independent properties against an already attributed opening."""
    first, last = calendar_utc(utc_before), calendar_utc(utc_after)
    if not timedelta(0) <= last - first <= timedelta(seconds=10):
        raise ValueError("falta un intervalo UTC independiente y acotado para la apertura")
    raw = raw_deal_time(opening_deal)
    candidates = [h for h in OFFSETS if first <= raw - timedelta(hours=h) <= last]
    if len(candidates) != 1:
        raise ValueError("offset del epoch de apertura no verificable")
    deal_offset = candidates[0]
    utc = raw - timedelta(hours=deal_offset)
    center = utc.replace(microsecond=0)
    windows = []

    def probe(offset, a, b):
        read_clock()
        mid = center + timedelta(hours=offset)
        left, right = mid + timedelta(seconds=a), mid + timedelta(seconds=b)
        entries = api.history_deals_get(left, right)
        if entries is None:
            raise ValueError("consulta histórica por fechas indisponible en el diagnóstico")
        matches = [d for d in entries if d.ticket == opening_deal.ticket]
        key_fields = ("position_id", "order", "symbol", "entry", "type", "volume", "price")
        if (len(matches) > 1 or (matches and (raw_deal_time(matches[0]) != raw or any(
                getattr(matches[0], key) != getattr(opening_deal, key) for key in key_fields)))):
            raise ValueError("deal de apertura contradictorio entre ambas consultas")
        windows.append({"query_offset_hours": offset, "from": left.isoformat(), "to": right.isoformat(),
                        "deal_count": len(entries), "anchor_found": bool(matches)})
        return bool(matches)

    matches = [h for h in OFFSETS if probe(h, -3, 3)]
    if len(matches) != 1:
        raise ValueError("offset de la consulta por fechas ambiguo o no verificado")
    query_offset = matches[0]
    before = probe(query_offset, -8, -4)
    after = probe(query_offset, 4, 8)
    if before or after:
        raise ValueError("los límites de la consulta por fechas no excluyen el deal")
    return {"query_offset_hours": query_offset, "deal_offset_hours": deal_offset,
            "opening_time": opening_deal.time, "opening_time_msc": opening_deal.time_msc,
            "opening_utc": utc.isoformat(), "windows": windows}

