import json
import os
import psutil
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import MetaTrader5 as mt5
import config
import continuous_demo as demo
import csv_storage
import multi_demo
import order_manager


class ContinuousLauncherTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix=".launcher-test-", dir=config.BASE_DIR)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.name = config.account_state_namespace(multi_demo.SERVER, 333)
        namespace = patch.object(config, "ACCOUNT_STATE_NAMESPACE", self.name)
        namespace.start()
        self.addCleanup(namespace.stop)
        identity = patch.object(multi_demo, "identity", return_value=(object(), object()))
        self.verify_identity = identity.start()
        self.addCleanup(identity.stop)
        self.identity = dict(EXPECTED_ACCOUNT_LOGIN=333, PREVIOUS_DEMO_ACCOUNT_LOGIN=222,
                             ACCOUNT_STATE_NAMESPACE=self.name, EXPECTED_SERVER=multi_demo.SERVER, BOT_MAGIC=123456)
        self.paths = demo.legacy_paths(self.root, self.name)
        self.api = Mock(spec=mt5)
        for name in ("DEAL_ENTRY_IN", "DEAL_ENTRY_OUT", "DEAL_TYPE_BUY", "DEAL_TYPE_SELL",
                     "ORDER_TYPE_BUY", "ORDER_TYPE_SELL", "TRADE_ACTION_DEAL",
                     "TRADE_RETCODE_DONE", "TRADE_RETCODE_DONE_PARTIAL", "DEAL_REASON_CLIENT",
                     "DEAL_REASON_MOBILE", "DEAL_REASON_WEB", "DEAL_REASON_SL", "DEAL_REASON_TP"):
            setattr(self.api, name, getattr(mt5, name))
        self.api.positions_get.return_value = self.api.orders_get.return_value = ()
        self.api.history_deals_get.return_value = ()
        self.now = datetime.now(timezone.utc)
        self.api.order_send.side_effect = AssertionError("real order")
        self.api.order_check.side_effect = AssertionError("trade check in read-only launcher")
        self.api.account_info.return_value = SimpleNamespace(equity=1000, margin_free=1000)
        self.manifest = json.loads((config.BASE_DIR / "MULTI_DEMO_PROFILE.json").read_text(encoding="utf-8"))
        self.manifest["authorized_namespace"] = self.name
        start = self.now.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=1)
        self.manifest["deal_clock"] = {
            "version": 1, "server": multi_demo.SERVER, "authorized_namespace": self.name,
            "verified_at_utc": (self.now - timedelta(minutes=1)).isoformat(),
            "expires_at_utc": (self.now + timedelta(hours=23)).isoformat(),
            "utc_reference": {"source": "NTP:mock", "observed_at_utc":
                              (self.now - timedelta(minutes=1)).isoformat(), "round_trip_seconds": 0.1},
            "segments": [{"valid_from_utc": start.isoformat(),
                          "valid_until_utc": (start + timedelta(days=3)).isoformat(),
                          "query_offset_hours": 2, "deal_offset_hours": 2,
                          "query_source": "mock bounded historical query",
                          "deal_source": "mock UTC-bound opening deal"}],
        }
        self.manifest_path = self.root / "profile.json"
        self.manifest_path.write_text(json.dumps(self.manifest), encoding="utf-8")
        self.args = SimpleNamespace(profile=self.manifest_path, terminal_path="mock-terminal", activate_demo=False)

    def write_closed(self, *, closed_volume=0.01, manual_stale=False):
        trial, claim, timer, risk, latch, pending, ownership = self.paths
        fill = dict(status="within_budget", volume=0.01, entry_price=1.30411, sl=1.30314,
                    tp=1.30578, account_currency="USD", block_new_entries=False, position_ticket=51)
        link = dict(symbol="GBPUSD", direction="BUY", order_ticket=40, deal_ticket=1, position_ticket=51)
        stamp = self.now.isoformat()
        trial.write_text(json.dumps(dict(
            **link, attempt=1, status="filled_protected" if manual_stale else "closed",
            time_limit_namespace=self.name, claimed_at_utc=stamp, confirmed_fill_utc=stamp,
            request=dict(symbol="GBPUSD", type=mt5.ORDER_TYPE_BUY, action=mt5.TRADE_ACTION_DEAL,
                         volume=0.01, magic=123456),
            response=dict(order=40, deal=1, retcode=mt5.TRADE_RETCODE_DONE, price=1.30411, volume=0.01),
            protection_confirmed=True, emergency_close_attempted=False, initial_risk=0.00097,
            sl_initial=1.30314, tp_initial=1.30578, risk_reconciliation=fill,
        )))
        claim.touch()
        pending.write_text("{}")
        risk.write_text(json.dumps(dict(**link, status="fill_reconciled_within_budget", locked=False,
                                        broker_send_started=False)))
        if manual_stale:
            ownership.write_text(json.dumps({"51": {"initial_risk": 0.00097, "sl_initial": 1.30314,
                "tp_initial": 1.30578, "conservative_risk": {"post_fill": fill}}}))
        with closing(sqlite3.connect(timer)) as db, db:
            db.execute("CREATE TABLE trial (id INTEGER, payload TEXT)")
            db.execute("INSERT INTO trial VALUES (1, ?)", (json.dumps(dict(
                status="tracking" if manual_stale else "closed", position_id=61, ticket=51, order=40,
                symbol="GBPUSD", direction="BUY", namespace=self.name, opening_deals=[1],
                initial_volume=0.01, entry_price=1.30411, claim_utc=stamp, fill_utc=stamp,
                submission_started=False,
            )),))
            db.execute("CREATE TABLE audit (event TEXT)")
            db.executemany("INSERT INTO audit VALUES (?)", [("entry_time_checks_passed",), ("tracking",)])
        common = dict(position_id=61, symbol="GBPUSD", fee=0, commission=0, swap=0)
        self.api.history_deals_get.return_value = (
            SimpleNamespace(**common, ticket=1, order=40, entry=mt5.DEAL_ENTRY_IN,
                            type=mt5.DEAL_TYPE_BUY, volume=0.01, magic=123456, profit=0,
                            price=1.30411, time_msc=1000, reason=mt5.DEAL_REASON_EXPERT),
            SimpleNamespace(**common, ticket=2, order=41, entry=mt5.DEAL_ENTRY_OUT,
                            type=mt5.DEAL_TYPE_SELL, volume=closed_volume, magic=0, profit=0.48,
                            price=1.30459, time_msc=2000,
                            reason=mt5.DEAL_REASON_CLIENT if manual_stale else mt5.DEAL_REASON_SL),
        )

    def rewrite_json(self, path, **changes):
        record = json.loads(path.read_text())
        record.update(changes)
        path.write_text(json.dumps(record))

    def test_transition_requires_flat_legacy_and_no_pending(self):
        self.api.positions_get.return_value = (SimpleNamespace(magic=123456),)
        with self.assertRaisesRegex(demo.Blocked, "position_open"):
            demo.verify_handover(self.api, self.paths, 123456, self.now)
        self.api.positions_get.return_value = ()
        self.api.orders_get.return_value = (object(),)
        with self.assertRaisesRegex(demo.Blocked, "pending_orders"):
            demo.verify_handover(self.api, self.paths, 123456, self.now)

    def test_latch_without_trial_evidence_blocks(self):
        self.paths[4].touch()
        with self.assertRaisesRegex(demo.Blocked, "uncertain"):
            demo.verify_handover(self.api, self.paths, 123456, self.now)

    def test_recent_history_without_local_attempt_requires_reconciliation(self):
        self.api.history_deals_get.return_value = (SimpleNamespace(symbol="GBPUSD", magic=123456),)
        with self.assertRaisesRegex(demo.Blocked, "fill_without_state"):
            demo.verify_handover(self.api, self.paths, 123456, self.now)

    def test_closed_history_proves_transition_without_writing_legacy(self):
        self.write_closed()
        self.paths[4].touch()
        saved = {p: p.read_bytes() for p in self.paths if p.is_file()}
        status, signature = demo.verify_handover(self.api, self.paths, 123456, self.now)
        self.assertEqual(status, "closed_reconciled")
        self.api.history_deals_get.assert_called_once_with(position=61)
        self.assertEqual(signature, demo.state_signature(self.paths))
        self.assertEqual(saved, {p: p.read_bytes() for p in self.paths if p.is_file()})
        self.api.order_send.assert_not_called()

    def test_manual_close_from_tracking_with_historical_risk_is_repeatable(self):
        self.write_closed(manual_stale=True)
        self.assertTrue(self.paths[-1].is_file())
        initial = demo.state_signature(self.paths)
        for _ in range(2):
            with self.assertLogs(demo.logger, level="INFO") as logs:
                self.assertEqual(demo.verify_handover(self.api, self.paths, 123456, self.now),
                                 ("manual_close_reconciled", initial))
            self.assertIn("neto=0.48 USD", logs.output[-1])
        self.assertEqual(demo.state_signature(self.paths), initial)
        self.assertTrue(self.paths[1].exists())
        self.api.order_send.assert_not_called()
        self.api.order_check.assert_not_called()

    def test_tracking_risk_wrong_ticket_or_extra_record_stays_blocked(self):
        self.write_closed(manual_stale=True)
        record = json.loads(self.paths[-1].read_text())
        self.paths[-1].write_text(json.dumps({"52": record["51"]}))
        with self.assertRaisesRegex(demo.Blocked, "ticket_mismatch"):
            demo.verify_handover(self.api, self.paths, 123456, self.now)

    def test_history_wrong_exit_position_or_opening_ticket_stays_blocked(self):
        self.write_closed(manual_stale=True)
        entry, exit_deal = self.api.history_deals_get.return_value
        entry.ticket = 777
        with self.assertRaisesRegex(demo.Blocked, "opening_deals_mismatch"):
            demo.verify_handover(self.api, self.paths, 123456, self.now)
        entry.ticket, exit_deal.position_id = 1, 999
        with self.assertRaisesRegex(demo.Blocked, "deal_history_unreconciled"):
            demo.verify_handover(self.api, self.paths, 123456, self.now)

    def test_history_missing_or_open_without_full_exit_stays_blocked(self):
        self.write_closed(manual_stale=True)
        entry, exit_deal = self.api.history_deals_get.return_value
        for deals, error in ((None, "deal_history"), ((entry,), "exit_volume"), ((exit_deal,), "deal_history")):
            self.api.history_deals_get.return_value = deals
            with self.assertRaisesRegex(demo.Blocked, error):
                demo.verify_handover(self.api, self.paths, 123456, self.now)

    def test_manual_partial_or_excess_exit_stays_blocked(self):
        self.write_closed(manual_stale=True, closed_volume=0.005)
        for volume in (0.005, 0.02):
            self.api.history_deals_get.return_value[1].volume = volume
            with self.assertRaisesRegex(demo.Blocked, "exit_volume"):
                demo.verify_handover(self.api, self.paths, 123456, self.now)

    def test_uncertain_timer_or_risk_marker_blocks_even_with_deals(self):
        self.write_closed(manual_stale=True)
        with closing(sqlite3.connect(self.paths[2])) as db, db:
            db.execute("INSERT INTO audit VALUES ('submission_reserved')")
        with self.assertRaisesRegex(demo.Blocked, "close_audit_unreconciled"):
            demo.verify_handover(self.api, self.paths, 123456, self.now)
        with closing(sqlite3.connect(self.paths[2])) as db, db:
            db.execute("DELETE FROM audit WHERE event = 'submission_reserved'")
        self.rewrite_json(self.paths[3], broker_send_started=True)
        with self.assertRaisesRegex(demo.Blocked, "risk_fill_unreconciled"):
            demo.verify_handover(self.api, self.paths, 123456, self.now)
        self.api.history_deals_get.assert_not_called()

    def test_interrupted_sqlite_transaction_is_not_read_as_final(self):
        self.write_closed(manual_stale=True)
        sidecar = Path(str(self.paths[2]) + "-journal")
        sidecar.write_bytes(b"unverified transaction")
        before = demo.state_signature(self.paths)
        with self.assertRaisesRegex(demo.Blocked, "timer_transaction_unreconciled"):
            demo.verify_handover(self.api, self.paths, 123456, self.now)
        self.assertEqual(demo.state_signature(self.paths), before)
        self.api.history_deals_get.assert_not_called()

    def test_prior_automatic_close_requires_its_reconciled_exit_deals(self):
        self.write_closed()
        with closing(sqlite3.connect(self.paths[2])) as db, db:
            data = json.loads(db.execute("SELECT payload FROM trial WHERE id=1").fetchone()[0])
            data["submission_started"] = True
            db.execute("UPDATE trial SET payload = ?", (json.dumps(data),))
        with self.assertRaisesRegex(demo.Blocked, "prior_close_request_unreconciled"):
            demo.verify_handover(self.api, self.paths, 123456, self.now)
        with closing(sqlite3.connect(self.paths[2])) as db, db:
            data["exit_deal_details"] = [{"ticket": 2}]
            db.execute("UPDATE trial SET payload = ?", (json.dumps(data),))
        self.assertEqual(demo.verify_handover(self.api, self.paths, 123456, self.now)[0],
                         "closed_reconciled")

    def test_bad_persisted_state_does_not_touch_claim(self):
        self.write_closed(manual_stale=True)
        self.paths[-1].write_text("{broken")
        initial = demo.state_signature(self.paths)
        with self.assertRaises(json.JSONDecodeError):
            demo.verify_handover(self.api, self.paths, 123456, self.now)
        self.assertEqual(demo.state_signature(self.paths), initial)
        self.api.history_deals_get.assert_not_called()

    def test_state_changes_during_proof_require_repeat_after_restart(self):
        self.write_closed(manual_stale=True)
        deals = self.api.history_deals_get.return_value
        def simulate_restart(**kwargs):
            self.paths[5].write_text("{ }")
            return deals
        self.api.history_deals_get.side_effect = simulate_restart
        with self.assertRaisesRegex(demo.Blocked, "changed_during_handover"):
            demo.verify_handover(self.api, self.paths, 123456, self.now)
        self.api.history_deals_get.side_effect = None
        self.assertEqual(demo.verify_handover(self.api, self.paths, 123456, self.now)[0],
                         "manual_close_reconciled")

    def test_account_change_or_pending_order_during_proof_blocks(self):
        self.write_closed(manual_stale=True)
        self.verify_identity.side_effect = [(object(), object()), PermissionError("identidad DEMO no verificada")]
        with self.assertRaisesRegex(PermissionError, "identidad"):
            demo.verify_handover(self.api, self.paths, 123456, self.now)
        self.verify_identity.side_effect = None
        self.api.orders_get.side_effect = [(), (), (SimpleNamespace(magic=123456),)]
        with self.assertRaisesRegex(demo.Blocked, "pending_orders"):
            demo.verify_handover(self.api, self.paths, 123456, self.now)

    def test_partial_or_uncertain_timed_close_does_not_allow_transition(self):
        self.write_closed(closed_volume=0.005)
        with self.assertRaisesRegex(demo.Blocked, "volume_unreconciled"):
            demo.verify_handover(self.api, self.paths, 123456, self.now)
        state = json.loads(self.paths[0].read_text())
        state["status"] = "position_absent_orders_pending"
        self.paths[0].write_text(json.dumps(state))
        with self.assertRaisesRegex(demo.Blocked, "close_unreconciled"):
            demo.verify_handover(self.api, self.paths, 123456, self.now)

    def test_namespace_and_unapproved_duration_rejected(self):
        with self.assertRaisesRegex(demo.Blocked, "identity"):
            demo.profile(self.manifest_path, "different")
        self.manifest["symbols"]["GBPUSD"]["duration_hours"] = 12
        self.manifest_path.write_text(json.dumps(self.manifest))
        with self.assertRaisesRegex(demo.Blocked, "duration"):
            demo.profile(self.manifest_path, self.name)

    def test_old_manager_blocks_before_opening_ipc(self):
        with patch.object(demo, "ROOT", self.root), patch.object(
            demo, "legacy_identity", return_value=self.identity
        ), patch.object(demo, "configure"):
            with self.assertRaisesRegex(demo.Blocked, "legacy_running"):
                demo.launch(self.args, api=self.api, clock=Mock(), require_running=Mock(),
                            check_processes=Mock(side_effect=demo.Blocked("legacy_running")))
        self.api.initialize.assert_not_called()
        self.api.order_send.assert_not_called()

    def test_default_launch_preflight_never_calls_order_api(self):
        self.api.initialize.return_value = True
        clock = Mock(return_value=datetime.now(timezone.utc))
        with (patch.object(demo, "ROOT", self.root),
              patch.object(demo, "legacy_identity", return_value=self.identity),
              patch.object(demo, "configure") as configure,
              patch.object(order_manager, "trading_authorized", return_value=True),
              patch.object(order_manager, "get_pending_orders", return_value={}),
              patch.object(order_manager, "conservative_risk_locked", return_value=False),
              patch.object(order_manager, "multi_unreconciled_closes", return_value=False),
              patch.object(multi_demo, "unresolved_on_disk", return_value=False),
              patch.object(multi_demo, "identity", return_value=(self.api.account_info.return_value, object()))):
            demo.launch(self.args, api=self.api, clock=clock, require_running=Mock(), check_processes=Mock())
            gate = configure.call_args.args[3]
            gate(entry=True, refresh=True)
            self.manifest["symbols"]["GBPUSD"]["entries"] = True
            self.manifest_path.write_text(json.dumps(self.manifest))
            with self.assertRaisesRegex(demo.Blocked, "cambio_de_alcance"):
                gate(entry=True, refresh=True)
        self.api.initialize.assert_called_once()
        self.api.shutdown.assert_called_once()
        self.api.order_send.assert_not_called()
        self.api.order_check.assert_not_called()

    def test_stale_clock_cannot_trade_and_new_reference_recovers(self):
        elapsed = [0]
        epoch = 1_800_000_000
        def now():
            return elapsed[0]
        ref = Mock(side_effect=[dict(estimated_epoch_at_receipt=epoch, mono_at_receipt=0,
                                     round_trip_seconds=0.1), OSError("no NTP"),
                                dict(estimated_epoch_at_receipt=epoch + 331, mono_at_receipt=331,
                                     round_trip_seconds=0.1)])
        clock = demo.Clock(ref, wall=lambda: epoch + now(), monotonic=now)
        self.assertEqual(clock().timestamp(), epoch)
        elapsed[0] = 301
        with self.assertRaisesRegex(demo.Blocked, "unavailable"):
            clock()
        elapsed[0] = 331
        self.assertEqual(clock().timestamp(), epoch + 331)

    def test_activation_dispatches_one_manager_only_after_verified_transition(self):
        with patch.object(csv_storage, "ensure_csv_schema"):
            import main

        self.args.activate_demo = True
        self.manifest["symbols"]["GBPUSD"]["entries"] = True
        self.manifest_path.write_text(json.dumps(self.manifest))
        self.api.initialize.return_value = True
        with (patch.object(demo, "ROOT", self.root),
              patch.object(demo, "STOP_FILE", self.root / "STOP"),
              patch.object(demo, "legacy_identity", return_value=self.identity),
              patch.object(demo, "configure"),
              patch.object(demo, "symbol_status", return_value="mock eligible"),
              patch.object(order_manager, "trading_authorized", return_value=True),
              patch.object(order_manager, "get_pending_orders", return_value={}),
              patch.object(order_manager, "conservative_risk_locked", return_value=False),
              patch.object(order_manager, "multi_unreconciled_closes", return_value=False),
              patch.object(multi_demo, "unresolved_on_disk", return_value=False),
              patch.object(multi_demo, "deal_clock", return_value=Mock()),
              patch.object(multi_demo, "identity", return_value=(self.api.account_info.return_value, object())),
              patch.object(main, "connect_mt5"),
              patch.object(main, "run", new_callable=Mock) as manager,
              patch.object(demo.asyncio, "run") as run):
            demo.launch(self.args, api=self.api, clock=lambda: self.now, require_running=Mock(),
                        check_processes=Mock())
        manager.assert_called_once()
        run.assert_called_once_with(manager.return_value)
        self.assertFalse(manager.call_args.kwargs["stop_requested"]())
        self.api.order_send.assert_not_called()


class OdooProcessTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix=".odoo-test-", dir=config.BASE_DIR)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        install = self.root / "Odoo 17.0.20260302"
        self.wrapper = install / "nssm" / "win64" / "nssm.exe"
        self.python = install / "python" / "python.exe"
        self.script = install / "server" / "odoo-bin"
        for path in (self.wrapper, self.python, self.script):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()
        self.service = dict(status="running", pid=100, binpath=str(self.wrapper))
        self.parent = Mock(pid=100, **{"create_time.return_value": 1000, "exe.return_value": str(self.wrapper),
                                      "is_running.return_value": True})
        self.child = Mock(pid=200, info={"name": "python.exe"},
                          **{"create_time.return_value": 2000, "exe.return_value": str(self.python),
                             "is_running.return_value": True, "ppid.return_value": 100,
                             "cmdline.side_effect": psutil.AccessDenied(200), "cwd.return_value": str(self.root)})
        patches = (
            patch.dict(os.environ, {"ProgramFiles": str(self.root)}),
            patch.object(demo, "_odoo_service_programs", return_value=tuple(map(str, (self.wrapper, self.python, self.script)))),
            patch.object(psutil, "win_service_get", return_value=Mock(**{"as_dict.return_value": self.service})),
            patch.object(psutil, "Process", side_effect={100: self.parent, 200: self.child}.__getitem__),
            patch.object(psutil, "process_iter", return_value=[self.child]),
        )
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def test_registered_odoo_service_and_private_interpreter_are_accepted(self):
        self.assertTrue(demo.is_verified_odoo_child(self.child, "python.exe"))
        demo.legacy_manager_absent(self.root)

    def test_unknown_inaccessible_python_with_same_parent_is_not_exempt(self):
        unknown = self.root / "python.exe"
        unknown.touch()
        self.child.exe.return_value = str(unknown)
        with self.assertRaisesRegex(demo.Blocked, "cannot_exclude"):
            demo.legacy_manager_absent(self.root)

    def test_reused_service_pid_or_inaccessible_image_is_not_exempt(self):
        self.parent.create_time.side_effect = [1000, 2500]
        self.assertFalse(demo.is_verified_odoo_child(self.child, "python.exe"))
        self.parent.create_time.side_effect = None
        self.child.exe.side_effect = psutil.AccessDenied(200)
        self.assertFalse(demo.is_verified_odoo_child(self.child, "python.exe"))

    def test_forex_using_odoo_python_still_blocks(self):
        self.child.cmdline.side_effect = None
        self.child.cmdline.return_value = [str(self.python), str(self.root / "main.py")]
        with self.assertRaisesRegex(demo.Blocked, "another_forex_manager"):
            demo.legacy_manager_absent(self.root)
        self.child.cwd.side_effect = psutil.AccessDenied(200)
        with self.assertRaisesRegex(demo.Blocked, "cannot_exclude"):
            demo.legacy_manager_absent(self.root)

    def test_service_or_application_path_mismatch_does_not_bypass(self):
        self.service["binpath"] = str(self.python)
        self.assertFalse(demo.is_verified_odoo_child(self.child, "python.exe"))
        self.service["binpath"] = str(self.wrapper)
        with patch.object(demo, "_odoo_service_programs", return_value=(str(self.wrapper), str(self.python), str(self.wrapper))):
            self.assertFalse(demo.is_verified_odoo_child(self.child, "python.exe"))


if __name__ == "__main__":
    unittest.main()

