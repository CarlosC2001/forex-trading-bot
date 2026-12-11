"""One-shot, read-only MT5 connection diagnostic.

The supervisor must pass the path of an already-running terminal64.exe.
Without that path this script exits without calling mt5.initialize(), which
prevents the library from starting or selecting another terminal instance.
"""
import argparse
import json
import os
import sys

import MetaTrader5 as mt5
import config
from mt5_data import MT5_INITIALIZE_TIMEOUT_MS


def emit(report, exit_code):
    print(json.dumps(report, ensure_ascii=False, allow_nan=False))
    raise SystemExit(exit_code)


def mt5_error():
    error = mt5.last_error()
    if isinstance(error, tuple) and len(error) >= 2:
        return {"code": error[0], "message": str(error[1])}
    return {"detail": str(error)}


parser = argparse.ArgumentParser()
parser.add_argument("--terminal-path")
args = parser.parse_args()

report = {
    "python_executable": sys.executable,
    "mt5_package_version": getattr(mt5, "__version__", "unknown"),
    "trading_mode_signals": config.TRADING_MODE == "signals",
    "real_trading_disabled": config.ALLOW_REAL_TRADING is False,
}

if not report["trading_mode_signals"] or not report["real_trading_disabled"]:
    report["status"] = "blocked_by_trading_configuration"
    emit(report, 4)

if not args.terminal_path or not os.path.isfile(args.terminal_path):
    report["status"] = "terminal_not_detected"
    report["initialize_called"] = False
    emit(report, 3)

if config.EXPECTED_ACCOUNT_LOGIN in (None, "") or not config.EXPECTED_SERVER:
    report["status"] = "expected_account_identity_not_configured"
    report["initialize_called"] = False
    emit(report, 5)

try:
    initialized = mt5.initialize(
        args.terminal_path,
        timeout=MT5_INITIALIZE_TIMEOUT_MS,
    )
except Exception as exc:
    report["status"] = "initialize_exception"
    report["initialize_called"] = True
    report["exception"] = f"{type(exc).__name__}: {exc}"
    emit(report, 6)

if not initialized:
    # Capture the MT5 diagnostic immediately, before making another API call.
    error = mt5_error()
    report["status"] = "initialize_rejected"
    report["initialize_called"] = True
    report["mt5_last_error"] = error
    emit(report, 7)

report["initialize_called"] = True
terminal = mt5.terminal_info()
account = mt5.account_info()
report["terminal_info_available"] = terminal is not None
report["account_info_available"] = account is not None
if terminal is None or account is None:
    report["status"] = "connection_incomplete"
    report["mt5_last_error"] = mt5_error()
    emit(report, 8)

trade_mode = getattr(account, "trade_mode", None)
if trade_mode == mt5.ACCOUNT_TRADE_MODE_DEMO:
    account_type = "demo"
elif trade_mode == mt5.ACCOUNT_TRADE_MODE_REAL:
    account_type = "real"
elif trade_mode == getattr(mt5, "ACCOUNT_TRADE_MODE_CONTEST", object()):
    account_type = "contest"
else:
    account_type = "unknown"

try:
    expected_login = int(config.EXPECTED_ACCOUNT_LOGIN)
except (TypeError, ValueError):
    expected_login = None

# The local diagnostic log contains only these identity fields; no password,
# token, balance, equity, or other account data is collected.
report.update({
    "terminal_connected": bool(getattr(terminal, "connected", False)),
    "terminal_path": getattr(terminal, "path", args.terminal_path),
    "account_login": getattr(account, "login", None),
    "account_server": getattr(account, "server", None),
    "account_type": account_type,
    "login_matches_expected": expected_login is not None and getattr(account, "login", None) == expected_login,
    "server_matches_expected": getattr(account, "server", None) == config.EXPECTED_SERVER,
    "demo_account": account_type == "demo",
})
report["status"] = "identity_checked"
emit(report, 0)
