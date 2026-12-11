$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

# Run this file from an interactive Windows PowerShell session on the desktop
# where the authorized MT5 terminal is already open. It never starts MT5.
$terminalProcesses = @(Get-Process -Name terminal64 -ErrorAction SilentlyContinue)
if ($terminalProcesses.Count -ne 1) {
    Write-Output "BLOCKED: expected exactly one already-running terminal64.exe; found $($terminalProcesses.Count). No MT5 API call was made."
    exit 2
}

$currentSession = (Get-Process -Id $PID).SessionId
$terminal = $terminalProcesses[0]
if ($terminal.SessionId -ne $currentSession) {
    Write-Output "BLOCKED: terminal64.exe is in a different Windows session. Run this from the desktop session containing MT5. No MT5 API call was made."
    exit 3
}
if ([string]::IsNullOrWhiteSpace($terminal.Path) -or -not (Test-Path -LiteralPath $terminal.Path)) {
    Write-Output "BLOCKED: could not resolve the existing terminal executable. No MT5 API call was made."
    exit 4
}

$python = 'C:\Users\carlo\AppData\Local\Programs\Python\Python310\python.exe'
if (-not (Test-Path -LiteralPath $python)) {
    Write-Output "BLOCKED: the configured Python 3.10.11 interpreter is unavailable. No MT5 API call was made."
    exit 5
}

$projectRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$tempRoot = [IO.Path]::GetTempPath()
$runDirectory = Join-Path $tempRoot ('forexbot_t42_readonly_' + [Guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $runDirectory | Out-Null
$pythonFile = Join-Path $runDirectory 'readonly_probe.py'
$stdoutFile = Join-Path $runDirectory 'stdout.txt'
$stderrFile = Join-Path $runDirectory 'stderr.txt'

$pythonSource = @'
import json
import math
import os
import sys
from collections import defaultdict
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP

project_root = os.environ["T42_PROJECT_ROOT"]
terminal_path = os.environ["T42_EXISTING_TERMINAL_PATH"]
sys.path.insert(0, project_root)

def stage(name):
    print("stage=" + name, file=sys.stderr, flush=True)

result = {
    "scope": "read_only",
    "orders_api_called": False,
    "trading_mode": None,
    "allow_real_trading": None,
    "conservative_risk_enabled": None,
    "pricing_model": "STANDARD (confirmed by user's IC Markets Client Area capture)",
    "additional_fees_confirmed": False,
    "swap_in_risk_calculation": False,
}

try:
    stage("python_started")
    import MetaTrader5 as mt5
    import config
    from mt5_data import calibrate_live_tick_timestamp

    result["python_version"] = sys.version.split()[0]
    result["mt5_api_version"] = getattr(mt5, "__version__", None)
    if sys.version_info[:2] != (3, 10):
        raise RuntimeError("Python 3.10 is required; MT5 initialization was skipped")
    result["trading_mode"] = config.TRADING_MODE
    result["allow_real_trading"] = bool(config.ALLOW_REAL_TRADING)
    result["conservative_risk_enabled"] = bool(config.ENABLE_CONSERVATIVE_RISK)
    result["risk_per_trade_pct"] = float(config.RISK_PER_TRADE_PCT)
    result["expected_server_match_only"] = None
    result["authorized_identity_match_only"] = None
    result["demo_mode"] = None

    stage("initialize_started_existing_terminal_path")
    initialized = bool(mt5.initialize(path=terminal_path, timeout=10000))
    result["initialize_ok"] = initialized
    if not initialized:
        result["mt5_error"] = str(mt5.last_error())
    else:
        try:
            stage("account_info_started")
            account = mt5.account_info()
            terminal_info = mt5.terminal_info()
            if account is None:
                result["account_query_ok"] = False
                result["mt5_error"] = str(mt5.last_error())
            else:
                result["account_query_ok"] = True
                server = str(account.server)
                demo = account.trade_mode == mt5.ACCOUNT_TRADE_MODE_DEMO
                identity_ok = (
                    account.login == config.EXPECTED_ACCOUNT_LOGIN
                    and server == config.EXPECTED_SERVER
                )
                result["server"] = server
                result["expected_server_match_only"] = server == config.EXPECTED_SERVER
                result["authorized_identity_match_only"] = bool(identity_ok)
                result["demo_mode"] = bool(demo)
                result["terminal_connected"] = bool(terminal_info.connected) if terminal_info else False

                if not (demo and identity_ok and result["terminal_connected"]):
                    result["market_data_skipped"] = "account_identity_or_demo_check_failed"
                else:
                    result["currency"] = str(account.currency)
                    result["balance"] = float(account.balance)
                    result["equity"] = float(account.equity)
                    result["margin_used"] = float(account.margin)
                    result["free_margin"] = float(account.margin_free)
                    result["risk_budget_0_25_pct"] = float(account.equity) * 0.0025

                    stage("positions_and_orders_started")
                    positions = mt5.positions_get()
                    pending_orders = mt5.orders_get()
                    result["positions_query_ok"] = positions is not None
                    result["orders_query_ok"] = pending_orders is not None
                    if positions is None or pending_orders is None:
                        result["exposure_query_error"] = str(mt5.last_error())
                    else:
                        volume_by_symbol_direction = defaultdict(float)
                        for position in positions:
                            direction = "BUY" if position.type == mt5.POSITION_TYPE_BUY else "SELL"
                            volume_by_symbol_direction[(position.symbol, direction)] += float(position.volume)
                        pending_volume_by_symbol = defaultdict(float)
                        for order in pending_orders:
                            pending_volume_by_symbol[str(order.symbol)] += float(
                                getattr(order, "volume_current", getattr(order, "volume_initial", 0.0))
                            )
                        result["exposure"] = {
                            "open_position_count": len(positions),
                            "pending_order_count": len(pending_orders),
                            "position_lots_by_symbol_direction": [
                                {"symbol": key[0], "direction": key[1], "lots": round(value, 8)}
                                for key, value in sorted(volume_by_symbol_direction.items())
                            ],
                            "pending_order_lots_by_symbol": [
                                {"symbol": key, "lots": round(value, 8)}
                                for key, value in sorted(pending_volume_by_symbol.items())
                            ],
                            "tickets_emitted": False,
                        }

                    stage("eurusd_symbol_and_tick_started")
                    info = mt5.symbol_info("EURUSD")
                    tick = mt5.symbol_info_tick("EURUSD")
                    result["eurusd_available"] = info is not None
                    if info is None or tick is None:
                        result["eurusd_query_error"] = str(mt5.last_error())
                    else:
                        result["eurusd_specs"] = {
                            "select": bool(info.select),
                            "visible": bool(info.visible),
                            "digits": int(info.digits),
                            "point": float(info.point),
                            "contract_size": float(info.trade_contract_size),
                            "tick_size": float(info.trade_tick_size),
                            "tick_value": float(info.trade_tick_value),
                            "volume_min": float(info.volume_min),
                            "volume_step": float(info.volume_step),
                            "volume_max": float(info.volume_max),
                            "currency_profit": str(info.currency_profit),
                            "trade_calc_mode": int(info.trade_calc_mode),
                        }
                        now = datetime.now(timezone.utc)
                        calibration = calibrate_live_tick_timestamp(tick, now, "EURUSD", server)
                        result["quote_calibration_ok"] = calibration is not None
                        if calibration is None:
                            result["quote_skipped_reason"] = "live_tick_not_fresh_or_calibrated"
                        else:
                            result["quote"] = {
                                "bid": float(tick.bid),
                                "ask": float(tick.ask),
                                "spread_points": (float(tick.ask) - float(tick.bid)) / float(info.point),
                                "raw_time_msc_preserved": int(calibration["raw_time_msc"]),
                                "effective_utc": datetime.fromtimestamp(
                                    calibration["effective_utc_epoch"], timezone.utc
                                ).isoformat(),
                                "age_seconds": float(calibration["age_seconds"]),
                                "offset_hours": int(calibration["offset_hours"]),
                            }

                            stage("order_calc_margin_started")
                            buy_margin = mt5.order_calc_margin(
                                mt5.ORDER_TYPE_BUY, "EURUSD", 0.01, float(tick.ask)
                            )
                            sell_margin = mt5.order_calc_margin(
                                mt5.ORDER_TYPE_SELL, "EURUSD", 0.01, float(tick.bid)
                            )
                            result["hypothetical_margin_0_01"] = {
                                "buy": None if buy_margin is None else float(buy_margin),
                                "sell": None if sell_margin is None else float(sell_margin),
                                "currency": str(account.currency),
                                "fits_current_free_margin": (
                                    None if buy_margin is None or sell_margin is None
                                    else bool(max(float(buy_margin), float(sell_margin)) <= float(account.margin_free))
                                ),
                            }
                            if buy_margin is None or sell_margin is None:
                                result["margin_calc_error"] = str(mt5.last_error())

                            # Representative historical stop distances: min/median/max
                            # observed in the existing EURUSD sample (36/79/149 points).
                            # Add the research-only 5-point entry and 5-point stop buffers.
                            point = Decimal(str(info.point))
                            quantum = Decimal(1).scaleb(-int(info.digits))
                            bid = Decimal(str(tick.bid))
                            ask = Decimal(str(tick.ask))
                            slip = Decimal("5") * point
                            cases = []
                            for distance_points in (36, 79, 149):
                                distance = Decimal(distance_points) * point
                                buy_fill = (ask + slip).quantize(quantum, rounding=ROUND_HALF_UP)
                                buy_nominal_sl = (ask - distance).quantize(quantum, rounding=ROUND_HALF_UP)
                                buy_adverse_sl_fill = (buy_nominal_sl - slip).quantize(quantum, rounding=ROUND_HALF_UP)
                                sell_fill = (bid - slip).quantize(quantum, rounding=ROUND_HALF_UP)
                                sell_nominal_sl = (bid + distance).quantize(quantum, rounding=ROUND_HALF_UP)
                                sell_adverse_sl_fill = (sell_nominal_sl + slip).quantize(quantum, rounding=ROUND_HALF_UP)
                                buy_profit = mt5.order_calc_profit(
                                    mt5.ORDER_TYPE_BUY, "EURUSD", 0.01, float(buy_fill), float(buy_adverse_sl_fill)
                                )
                                sell_profit = mt5.order_calc_profit(
                                    mt5.ORDER_TYPE_SELL, "EURUSD", 0.01, float(sell_fill), float(sell_adverse_sl_fill)
                                )
                                buy_loss = None if buy_profit is None or float(buy_profit) >= 0 else -float(buy_profit)
                                sell_loss = None if sell_profit is None or float(sell_profit) >= 0 else -float(sell_profit)
                                budget = float(account.equity) * 0.0025
                                cases.append({
                                    "historical_sl_distance_points": distance_points,
                                    "entry_slippage_budget_points": 5,
                                    "stop_execution_slippage_budget_points": 5,
                                    "buy_gross_loss_0_01": buy_loss,
                                    "sell_gross_loss_0_01": sell_loss,
                                    "risk_budget_0_25_pct": budget,
                                    "buy_gross_within_budget": None if buy_loss is None else buy_loss <= budget,
                                    "sell_gross_within_budget": None if sell_loss is None else sell_loss <= budget,
                                    "valuation_error": bool(
                                        buy_profit is None or sell_profit is None
                                        or float(buy_profit) >= 0 or float(sell_profit) >= 0
                                    ),
                                })
                            result["hypothetical_gross_stop_risk_0_01"] = cases
                            result["costs_note"] = (
                                "Standard commission reference is USD 0/lot/side; additional fees are unverified; "
                                "swap is not included. Do not treat gross affordability as final conservative approval."
                            )
                            result["spread_note"] = "Spread is represented by executable Bid/Ask; not charged again."
        finally:
            mt5.shutdown()
except Exception as exc:
    result["error_type"] = type(exc).__name__
    result["error"] = str(exc)[:250]

print(json.dumps(result, ensure_ascii=False, sort_keys=True), flush=True)
'@

try {
    Set-Content -LiteralPath $pythonFile -Value $pythonSource -Encoding UTF8
    $env:T42_PROJECT_ROOT = $projectRoot
    $env:T42_EXISTING_TERMINAL_PATH = $terminal.Path
    $arguments = '"' + $pythonFile + '"'
    $process = Start-Process -FilePath $python -ArgumentList $arguments -WorkingDirectory $projectRoot -PassThru -WindowStyle Hidden -RedirectStandardOutput $stdoutFile -RedirectStandardError $stderrFile
    $watch = [Diagnostics.Stopwatch]::StartNew()
    $limitReason = $null
    while (-not $process.HasExited) {
        Start-Sleep -Milliseconds 250
        $process.Refresh()
        if ($process.HasExited) { break }
        if ($watch.Elapsed.TotalSeconds -gt 90) {
            $limitReason = '90-second timeout'
            Stop-Process -Id $process.Id -Force -ErrorAction SilentlyContinue
            break
        }
        $workingSet = 0
        try { $workingSet = $process.WorkingSet64 } catch { if ($process.HasExited) { break } }
        if ($workingSet -gt 512MB) {
            $limitReason = '512-MiB memory limit'
            Stop-Process -Id $process.Id -Force -ErrorAction SilentlyContinue
            break
        }
    }
    if ($limitReason) {
        Write-Output "BLOCKED: Python helper stopped at the $limitReason. MT5 was not terminated. Last stage output:"
        if (Test-Path -LiteralPath $stderrFile) { Get-Content -LiteralPath $stderrFile }
        exit 6
    }
    $process.WaitForExit()
    if (Test-Path -LiteralPath $stderrFile) { Get-Content -LiteralPath $stderrFile }
    if (Test-Path -LiteralPath $stdoutFile) { Get-Content -LiteralPath $stdoutFile }
    exit $process.ExitCode
}
finally {
    Remove-Item Env:\T42_PROJECT_ROOT -ErrorAction SilentlyContinue
    Remove-Item Env:\T42_EXISTING_TERMINAL_PATH -ErrorAction SilentlyContinue
    if (Test-Path -LiteralPath $runDirectory) {
        Remove-Item -LiteralPath $runDirectory -Recurse -Force -ErrorAction SilentlyContinue
    }
}
