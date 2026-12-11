# Forex Bot backtesting

This package is a research-only execution simulator. It does not import
main.py, initialize MT5 on import, change TRADING_MODE, or send orders.

## Signal generation

signals.py calls the production indicators.add_indicators() and
strategy.generate_signal() functions. For each candidate it supplies only
the two completed context bars, the target closed M15 bar, and a synthetic
next-row placeholder. The placeholder copies no future quote data. Candidate
execution time is the close time of that M15 bar; fill is the first supplied
tick at or after that timestamp.

## Market data

Use collect_mt5_history.py explicitly to collect a chosen period. It verifies
the configured DEMO identity, calls only MT5 rate/tick history APIs, and writes
into a new output directory. It refuses to overwrite existing output and
accepts --symbols for a small staged sample. Request timestamps must include a
timezone; MT5 epoch fields are converted directly to UTC without using the
current server offset. The original epoch seconds, tick milliseconds, response
sequence and normalized UTC timestamp are retained. The manifest records the
server name, bounds, source ordering, duplicate timestamps and quote checks;
bounds alone do not prove continuous tick coverage.

For a staged sample with different candle and tick ranges, pass
--ticks-start/--ticks-end separately, for example:

python -m backtesting.collect_mt5_history --start 2026-09-01T00:00:00+00:00 --end 2026-09-09T00:00:00+00:00 --ticks-start 2026-09-08T00:00:00+00:00 --ticks-end 2026-09-09T00:00:00+00:00 --symbols EURUSD --output-dir backtesting/historical_sample_eurusd_2026-09-01_2026-09-09

Use `--rates-only` for indicator warmup ranges outside the requested tick
period. An empty rates response is recorded as an empty interval; no bars are
fabricated. A `None` response remains an MT5 query error.

This path intentionally does not call mt5_data.py's live-bar normalizer. That
module infers the current whole-hour server offset from a recent tick and
rejects histories crossing its configured seasonal transition dates. Historical
UTC epochs from copy_rates_range/copy_ticks_range need no GMT+2/GMT+3 shift.

Required input files are <SYMBOL>_M15.csv and <SYMBOL>_ticks.csv with the
collector's headers. market_data.py rejects naive timestamps, malformed OHLC,
duplicate bars, invalid quotes and unparseable source times. The collector
retains invalid raw tick rows for diagnosis; those files must pass this strict
loader before being used in a simulation.

## Historical assumptions required to run

run_backtest() requires an explicit starting equity, broker volume/stop
specifications, a slippage scenario, commission/fee values, and callable
historical models for P/L conversion, margin and swap. It fails closed when
those inputs are absent. This avoids assuming today's contract conversion,
margin rules, costs or slippage applied throughout a historical period.

Ticks determine execution, spread, SL/TP triggers and stop-management checks.
Break Even and Trailing use the unchanged STRATEGY_CONFIG and the
five-second supervisor cadence from production. SL/TP are evaluated on each
tick before the manager can move a stop. The simulator does not force-close
positions at the data boundary; those positions are reported as open.

Before execution replay, run_backtest() requires an explicit
bar_price_source_by_symbol mapping (BID or LAST) from the saved dataset
provenance. It reconstructs every fully covered M15 bar from that price in the
overlapping ticks and fails closed if ticks are missing, unordered in their
source sequence, or inconsistent with bar OHLC beyond half a broker tick.
Generated signals are limited to the interval covered by ticks; stale signals
from earlier warm-up bars cannot be filled by a later first quote. Indicators
consume the supplied M15 OHLC source. Execution still enters BUY at Ask,
enters SELL at Bid, exits BUY at Bid and exits SELL at Ask.

export_result() writes only new research files and refuses to overwrite any
prior result file.

## Reproducing the first baseline

1. Freeze production sources with python -m backtesting.freeze_reference.
2. Collect and archive M15/tick data and a historical broker-spec/cost model.
3. Supply the same starting equity and data/model snapshots to the simulation.
4. Export the result into a new, period-named directory.

The August–September 2026 broker-position ledger is an execution reference,
not a substitute for continuous M15 bars and ticks. It cannot independently
recreate signals or intrabar management.
