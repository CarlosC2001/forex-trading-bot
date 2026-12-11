"""Create an immutable checksum manifest for the current production baseline."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

import config


ROOT = Path(__file__).resolve().parents[1]
OUTPUT = Path(__file__).with_name("baseline_manifest.json")
FILES = (
    "strategy.py",
    "indicators.py",
    "config.py",
    "session_filter.py",
    "mt5_data.py",
    "main.py",
    "order_manager.py",
    "trade_manager.py",
    "position_manager.py",
    "break_even.py",
    "trailing_stop.py",
)


def create_manifest() -> dict:
    file_hashes = {}
    for relative in FILES:
        path = ROOT / relative
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        file_hashes[relative] = digest
    parameters = {
        "symbols": list(config.PAIRS),
        "timeframe": config.TIMEFRAME,
        "risk_per_trade_pct": config.RISK_PER_TRADE_PCT,
        "max_total_risk_pct": config.MAX_TOTAL_RISK_PCT,
        "max_open_positions": config.MAX_OPEN_POSITIONS,
        "daily_loss_limit_pct": config.DAILY_LOSS_LIMIT_PCT,
        "use_session_filter": config.USE_SESSION_FILTER,
        "strategy_config": config.STRATEGY_CONFIG,
        "risk_reward": config.RISK_REWARD,
        "max_spread": config.MAX_SPREAD,
        "position_poll_seconds": 5,
        "trading_mode": config.TRADING_MODE,
        "allow_real_trading": config.ALLOW_REAL_TRADING,
    }
    fingerprint_source = json.dumps(
        {"files": file_hashes, "parameters": parameters},
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    ).encode("utf-8")
    return {
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "baseline_sha256": hashlib.sha256(fingerprint_source).hexdigest(),
        "files_sha256": file_hashes,
        "parameters": parameters,
        "account_identity_or_credentials_included": False,
    }


def main() -> None:
    if OUTPUT.exists():
        raise FileExistsError(f"Refusing to overwrite baseline manifest: {OUTPUT}")
    manifest = create_manifest()
    temp = OUTPUT.with_suffix(".json.tmp")
    temp.write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8")
    temp.replace(OUTPUT)
    print(manifest["baseline_sha256"])


if __name__ == "__main__":
    main()
