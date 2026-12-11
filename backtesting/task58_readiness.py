"""Offline audit of strategy stops. No trading or MT5 connection."""

from collections import Counter
import csv
from dataclasses import asdict
from decimal import Decimal
import json
import logging
import math
from pathlib import Path
from statistics import median

from config import CANDLES, RISK_PER_TRADE_PCT
from conservative_risk import _floor_volume
from indicators import add_indicators
from backtesting.engine import BacktestError, SymbolSpec, _round_tick, validate_stops
from backtesting.market_data import load_rates_csv
from backtesting.multi_symbol_readiness import SYMBOLS, load_registry
from backtesting.signals import evaluate_closed_bar


ROOT = Path(__file__).resolve().parent
OBSERVATION = ROOT / "diagnostics/tarea54_runs/20261119T161024Z_ab0f9797895f44528b01f9d9b4c61c28"
RESEARCH_EQUITY = 1000.0


def strategy_stops(bars, symbol):
    """Replay each closed bar with the 249 closed rows available to production."""
    if symbol not in SYMBOLS:
        raise ValueError("symbol outside Task 58 scope")
    closed_count = CANDLES - 1
    for end in range(closed_count - 1, len(bars)):
        features = add_indicators(bars.iloc[end + 1 - closed_count:end + 1])
        candidate = evaluate_closed_bar(features, symbol, len(features) - 1)
        if candidate is not None:
            yield candidate


def quote_spec(symbol, info):
    return SymbolSpec(
        symbol=symbol, point=info["point"], tick_size=info["trade_tick_size"], digits=info["digits"],
        volume_min=info["volume_min"], volume_max=info["volume_max"], volume_step=info["volume_step"],
        stops_level_points=info["trade_stops_level"], freeze_level_points=info["trade_freeze_level"],
        slippage_points=None, commission_per_lot_side=None, fee_per_lot_side=None,
    )


def adverse_prices(direction, entry, stop, spec, entry_points, stop_points):
    if direction not in ("BUY", "SELL"):
        raise ValueError("unknown direction")
    sign = Decimal(1 if direction == "BUY" else -1)
    point = Decimal(str(spec.point))
    entry = Decimal(str(entry)) + sign * Decimal(str(entry_points)) * point
    stop = Decimal(str(stop)) - sign * Decimal(str(stop_points)) * point
    return (_round_tick(entry, spec.tick_size, spec.digits, upward=direction == "BUY"),
            _round_tick(stop, spec.tick_size, spec.digits, upward=direction == "SELL"))


def _span(values):
    return None if not values else [min(values), median(values), max(values)]


def assess_archived_stops(symbol, bars, observation):
    """Use real strategy distances and the separately recorded quote as sensitivity inputs."""
    info = observation["specification"]
    spec = quote_spec(symbol, info)
    samples = observation.get("live_samples", [])
    saved_quote = samples[-1]["original"] if samples else None
    # The historical Bid series and November quote are distinct observations.
    # Moving the distances to November is a sensitivity, never a simulated fill.
    usable_bid_anchor = saved_quote is not None and info.get("chart_mode") == 0
    tick_cash = info["trade_tick_value_loss"] * spec.volume_min
    cap = RESEARCH_EQUITY * RISK_PER_TRADE_PCT / 100
    rows = []
    for candidate in strategy_stops(bars, symbol):
        record = asdict(candidate)
        record["bar_open_utc"] = candidate.bar_open_utc.isoformat()
        record["signal_time_utc"] = candidate.signal_time_utc.isoformat()
        record["archive_clock"] = "source_epoch_label_unverified"
        distance = abs(candidate.signal_entry - candidate.sl)
        record["distance_ticks"] = distance / spec.tick_size
        record["close_to_stop_price_only_usd"] = distance / spec.tick_size * tick_cash
        record["price_only_volume_upper_bound"] = _floor_volume(
            spec.volume_min * cap / record["close_to_stop_price_only_usd"],
            spec.volume_min, spec.volume_max, spec.volume_step,
        )
        rows.append(record)
        if not usable_bid_anchor:
            continue
        bid, ask = saved_quote["bid"], saved_quote["ask"]
        entry = ask if candidate.direction == "BUY" else bid
        try:
            sl, _ = validate_stops(candidate.direction, bid, ask, bid + (candidate.sl - candidate.signal_entry),
                                   bid + (candidate.tp - candidate.signal_entry), spec)
        except BacktestError:
            record["snapshot_reject"] = "stop_or_target_geometry"
            continue
        adverse_entry, adverse_sl = adverse_prices(candidate.direction, entry, sl, spec, 5, 5)
        gross = abs(entry - sl) / spec.tick_size * tick_cash
        adverse = abs(adverse_entry - adverse_sl) / spec.tick_size * tick_cash
        record.update(snapshot_gross_usd=gross, snapshot_adverse_usd=adverse)
        # Directional point-mode carry estimate for sensitivity only.
        if info["swap_mode"] == 1:
            raw = info["swap_long" if candidate.direction == "BUY" else "swap_short"]
            triple = max(0, -raw) * 3 * spec.point / spec.tick_size * tick_cash
            record["snapshot_adverse_plus_triple_usd_before_fees"] = adverse + triple
            record["budget_remaining_for_unverified_fees_usd"] = cap - adverse - triple
            record["snapshot_volume_upper_bound_before_fees"] = _floor_volume(
                spec.volume_min * cap / (adverse + triple), spec.volume_min, spec.volume_max, spec.volume_step,
            )
    return rows


def summarize_rows(rows, equity=RESEARCH_EQUITY):
    cap = equity * RISK_PER_TRADE_PCT / 100
    stats = {}
    for side in ("BUY", "SELL"):
        subset = [row for row in rows if row["direction"] == side]
        metrics = (
            "distance_ticks", "close_to_stop_price_only_usd", "snapshot_gross_usd",
            "snapshot_adverse_usd", "snapshot_adverse_plus_triple_usd_before_fees",
        )
        summaries = {}
        for metric in metrics:
            values = [row[metric] for row in subset if metric in row]
            summaries[metric] = {"count": len(values), "min_median_max": _span(values)}
            if metric != "distance_ticks":
                summaries[metric]["over_budget"] = sum(value > cap + 1e-9 for value in values)
        stats[side] = {"signals": len(subset), "metrics": summaries,
                       "snapshot_rejections": dict(Counter(r["snapshot_reject"] for r in subset if "snapshot_reject" in r))}
    return stats


def inspect_recorded_signals(path):
    """Keep saved signal distances distinct from today's strategy replay."""
    cap = RESEARCH_EQUITY * RISK_PER_TRADE_PCT / 100
    by_symbol = {symbol: [] for symbol in SYMBOLS}
    seen = set()
    with Path(path).open(newline="", encoding="utf-8-sig") as stream:
        for row in csv.DictReader(stream):
            symbol = row["activo"]
            if symbol not in by_symbol:
                continue
            side = row["senal"]
            entry, sl, tp = (float(row[k]) for k in ("entrada", "sl", "tp"))
            sign = 1 if side == "BUY" else -1
            if (side not in ("BUY", "SELL") or not all(math.isfinite(x) and x > 0 for x in (entry, sl, tp))
                    or not (sign * (entry - sl) > 0 and sign * (tp - entry) > 0)):
                raise ValueError(f"{symbol}: invalid archived signal geometry")
            key = (symbol, row["fecha"], row["hora"], side, entry, sl, tp)
            if key not in seen:
                by_symbol[symbol].append(key)
                seen.add(key)
    for symbol, rows in by_symbol.items():
        info = json.loads((OBSERVATION / f"{symbol}.json").read_text(encoding="utf-8"))["specification"]
        tick_cash = info["trade_tick_value_loss"] * info["volume_min"]
        result = {}
        for side in ("BUY", "SELL"):
            ticks = [abs(entry - sl) / info["trade_tick_size"] for _, _, _, d, entry, sl, _ in rows if d == side]
            result[side] = {"count": len(ticks), "ticks_min_median_max": _span(ticks),
                            "price_only_usd_min_median_max": _span([t * tick_cash for t in ticks]),
                            "over_budget_price_only": sum(t * tick_cash > cap + 1e-9 for t in ticks)}
        yield symbol, result


def run_archive_audit(symbols=SYMBOLS):
    registry = load_registry()
    for symbol in symbols:
        source = ROOT / registry[symbol]["historical"]["folder"] / f"{symbol}_M15.csv"
        observation = json.loads((OBSERVATION / f"{symbol}.json").read_text(encoding="utf-8"))
        bars = load_rates_csv(source)
        rows = assess_archived_stops(symbol, bars, observation)
        yield symbol, {"bars": len(bars), "eligible_bars": len(bars) - CANDLES + 2,
                       "stats": summarize_rows(rows), "examples": rows[:2], "signals": rows}


if __name__ == "__main__":
    logging.getLogger("strategy").setLevel(logging.WARNING)
    for symbol, result in run_archive_audit():
        print(json.dumps({"symbol": symbol, **result}, allow_nan=False))
