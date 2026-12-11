"""Registro PRACTICE separado. No envía órdenes ni habilita operaciones."""
import hashlib
import json
import math
import sqlite3
import uuid
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

SERVER = "ICMarketsSC-Demo"


def _positive(value):
    return type(value) in (int, float) and math.isfinite(value) and value > 0


class PracticeJournal:
    def __init__(self, directory, *, login, server=SERVER):
        if type(login) is not int or login <= 0 or server != SERVER:
            raise ValueError("identidad PRACTICE inválida")
        self.login, self.server = login, server
        digest = hashlib.sha256(f"practice\0{server}\0{login}".encode()).hexdigest()[:20]
        self.path = Path(directory) / f"practice_journal.acct-{digest}.sqlite3"
        with self._connect() as db:
            db.execute("CREATE TABLE IF NOT EXISTS attempts (id TEXT PRIMARY KEY, symbol TEXT NOT NULL, candle TEXT NOT NULL, phase TEXT NOT NULL, payload TEXT NOT NULL, UNIQUE(symbol,candle))")

    def _connect(self):
        db = sqlite3.connect(self.path, timeout=5, isolation_level="IMMEDIATE")
        db.execute("PRAGMA synchronous=FULL")
        return db

    def _identity(self, api):
        account, terminal = api.account_info(), api.terminal_info()
        if (account is None or terminal is None or not terminal.connected
                or account.trade_mode != api.ACCOUNT_TRADE_MODE_DEMO
                or account.login != self.login or account.server != self.server or account.currency != "USD"):
            raise PermissionError("identidad DEMO no verificada")

    def _read(self, db, attempt_id):
        row = db.execute("SELECT phase,payload FROM attempts WHERE id=?", (attempt_id,)).fetchone()
        if not row:
            raise ValueError("intento inexistente")
        return row[0], json.loads(row[1])

    def get(self, attempt_id):
        with closing(self._connect()) as db:
            phase, data = self._read(db, attempt_id)
        return {**data, "phase": phase}

    def reserve(self, api, *, symbol, candle, direction, volume, sl, tp):
        self._identity(api)
        if symbol != "GBPUSD" or direction not in ("BUY", "SELL") or volume != 0.01 or not _positive(sl) or not _positive(tp):
            raise ValueError("solicitud PRACTICE inválida")
        if not isinstance(candle, datetime) or candle.utcoffset() != timezone.utc.utcoffset(candle) or candle.minute % 15 or candle.second or candle.microsecond:
            raise ValueError("vela M15 UTC inválida")
        attempt_id = uuid.uuid4().hex
        data = {"attempt_id": attempt_id, "account_identity_hash": self.path.stem, "server": self.server,
                "mode": "practice", "symbol": symbol, "candle_utc": candle.isoformat(),
                "direction": direction, "requested_volume": volume, "requested_sl": sl, "requested_tp": tp}
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM attempts WHERE phase IN ('reserved','submission_started','uncertain') LIMIT 1").fetchone():
                raise ValueError("intento sin conciliar")
            if db.execute("SELECT 1 FROM attempts WHERE symbol=? AND phase='confirmed'", (symbol,)).fetchone():
                raise ValueError("posición PRACTICE aún abierta")
            db.execute("INSERT INTO attempts VALUES (?,?,?,?,?)", (attempt_id, symbol, candle.isoformat(), "reserved", json.dumps(data)))
        return attempt_id

    def transition(self, api, attempt_id, target):
        self._identity(api)
        allowed = {"reserved": {"submission_started"}, "submission_started": {"uncertain"}}
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            phase, data = self._read(db, attempt_id)
            if target not in allowed.get(phase, set()):
                raise ValueError("transición no permitida")
            db.execute("UPDATE attempts SET phase=? WHERE id=? AND phase=?", (target, attempt_id, phase))

    def reject_before_submission(self, api, attempt_id, reason):
        """Only a reservation known not to have been submitted may be rejected."""
        self._identity(api)
        if not isinstance(reason, str) or not reason.strip():
            raise ValueError("motivo de rechazo requerido")
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            phase, data = self._read(db, attempt_id)
            if phase != "reserved":
                raise ValueError("rechazo posterior al envío requiere reconciliación")
            data["rejection_reason"] = reason
            db.execute("UPDATE attempts SET phase='rejected',payload=? WHERE id=?", (json.dumps(data), attempt_id))

    def confirm(self, api, attempt_id, *, order_ticket, deal_ticket, position):
        self._identity(api)
        if not all(type(v) is int and v > 0 for v in (order_ticket, deal_ticket, position.ticket, position.identifier)):
            raise ValueError("identificadores inválidos")
        deals = api.history_deals_get(position=position.identifier)
        positions = api.positions_get(ticket=position.ticket)
        if not deals or positions is None or len(positions) != 1:
            raise ValueError("posición o historial no verificables")
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            phase, data = self._read(db, attempt_id)
            side = api.DEAL_TYPE_BUY if data["direction"] == "BUY" else api.DEAL_TYPE_SELL
            matches = [d for d in deals if d.ticket == deal_ticket and d.order == order_ticket
                       and d.position_id == position.identifier and d.symbol == data["symbol"]
                       and d.entry == api.DEAL_ENTRY_IN and d.type == side]
            actual = positions[0]
            if (phase not in ("submission_started", "uncertain") or len(deals) != 1 or len(matches) != 1
                    or actual.ticket != position.ticket or actual.identifier != position.identifier
                    or actual.symbol != data["symbol"] or actual.type != side
                    or not all(_positive(v) for v in (actual.volume, actual.price_open, actual.sl, actual.tp))
                    or actual.volume > data["requested_volume"] + 1e-9
                    or not math.isclose(matches[0].volume, actual.volume, abs_tol=1e-9)
                    or not math.isclose(matches[0].price, actual.price_open, abs_tol=1e-9)
                    or not math.isclose(actual.sl, data["requested_sl"], abs_tol=1e-9)
                    or not math.isclose(actual.tp, data["requested_tp"], abs_tol=1e-9)
                    or not (actual.sl < actual.price_open < actual.tp if side == api.DEAL_TYPE_BUY else actual.tp < actual.price_open < actual.sl)):
                raise ValueError("fill o protección sin conciliar")
            data.update(order_ticket=order_ticket, deal_ticket=deal_ticket, position_ticket=actual.ticket,
                        position_id=actual.identifier, executed_volume=actual.volume, entry_price=actual.price_open,
                        confirmed_sl=actual.sl, confirmed_tp=actual.tp,
                        initial_risk=abs(actual.price_open - actual.sl), partial=actual.volume < data["requested_volume"] - 1e-9)
            db.execute("UPDATE attempts SET phase='confirmed',payload=? WHERE id=?", (json.dumps(data), attempt_id))
        return data

    def reconcile_close(self, api, attempt_id):
        self._identity(api)
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            phase, data = self._read(db, attempt_id)
            if phase != "confirmed":
                raise ValueError("posición no confirmada")
            positions = api.positions_get(ticket=data["position_ticket"])
            deals = api.history_deals_get(position=data["position_id"])
            if positions is None or positions or not deals:
                raise ValueError("cierre no verificable")
            side = api.DEAL_TYPE_BUY if data["direction"] == "BUY" else api.DEAL_TYPE_SELL
            opening = [d for d in deals if d.ticket == data["deal_ticket"] and d.order == data["order_ticket"] and d.entry == api.DEAL_ENTRY_IN and d.type == side]
            exits = [d for d in deals if d.entry == api.DEAL_ENTRY_OUT and d.type != side]
            if (len(opening) != 1 or len(opening) + len(exits) != len(deals) or not exits
                    or len({d.ticket for d in deals}) != len(deals)
                    or any(d.position_id != data["position_id"] or d.symbol != data["symbol"] or not _positive(d.volume) for d in deals)
                    or not math.isclose(opening[0].volume, data["executed_volume"], abs_tol=1e-9)
                    or not math.isclose(sum(d.volume for d in exits), data["executed_volume"], abs_tol=1e-9)):
                raise ValueError("historial de cierre incompleto o mezclado")
            data["exit_deal_tickets"] = [d.ticket for d in exits]
            db.execute("UPDATE attempts SET phase='closed_reconciled',payload=? WHERE id=?", (json.dumps(data), attempt_id))
        return data

    def recover_position(self, api, attempt_id):
        """Verify ownership against the current position and its full deal list."""
        self._identity(api)
        data = self.get(attempt_id)
        if data["phase"] != "confirmed":
            raise ValueError("posición no confirmada")
        positions = api.positions_get(ticket=data["position_ticket"])
        deals = api.history_deals_get(position=data["position_id"])
        if positions is None or len(positions) != 1 or not deals:
            raise ValueError("posición o historial no verificables")
        pos = positions[0]
        side = api.DEAL_TYPE_BUY if data["direction"] == "BUY" else api.DEAL_TYPE_SELL
        opening = [d for d in deals if d.ticket == data["deal_ticket"] and d.order == data["order_ticket"] and d.entry == api.DEAL_ENTRY_IN and d.type == side]
        exits = [d for d in deals if d.entry == api.DEAL_ENTRY_OUT and d.type != side]
        if (pos.ticket != data["position_ticket"] or pos.identifier != data["position_id"]
                or pos.symbol != data["symbol"] or pos.type != side
                or not all(_positive(v) for v in (pos.volume, pos.sl, pos.tp, pos.price_open))
                or not math.isclose(pos.price_open, data["entry_price"], abs_tol=1e-9)
                or len(opening) != 1 or len(opening) + len(exits) != len(deals)
                or len({d.ticket for d in deals}) != len(deals)
                or any(d.position_id != data["position_id"] or d.symbol != data["symbol"] or not _positive(d.volume) for d in deals)
                or not math.isclose(opening[0].volume, data["executed_volume"], abs_tol=1e-9)
                or not math.isclose(opening[0].volume - sum(d.volume for d in exits), pos.volume, abs_tol=1e-9)):
            raise ValueError("posición mezclada o sin protección verificable")
        return data
