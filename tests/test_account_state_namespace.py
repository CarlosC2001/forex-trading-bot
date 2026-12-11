import importlib.util
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import config


class AccountStateNamespaceTests(unittest.TestCase):
    def test_new_account_uses_separate_hashed_state_names_without_moving_old_files(self):
        previous_namespace = config.ACCOUNT_STATE_NAMESPACE
        try:
            with tempfile.TemporaryDirectory() as directory:
                legacy = Path(directory) / "demo_test_state.json"
                legacy.write_text('{"attempt":1}', encoding="utf-8")
                old_login = 52998984
                new_login = 12345678
                old_hash = config.account_state_namespace("ICMarketsSC-Demo", old_login)
                new_hash = config.account_state_namespace("ICMarketsSC-Demo", new_login)
                self.assertNotEqual(old_hash, new_hash)
                self.assertNotIn(str(new_login), new_hash)

                config.ACCOUNT_STATE_NAMESPACE = new_hash
                scoped = Path(config._account_state_path(str(legacy)))
                self.assertNotEqual(scoped, legacy)
                self.assertIn(f"acct-{new_hash}", scoped.name)
                self.assertFalse(scoped.exists())
                self.assertEqual(legacy.read_text(encoding="utf-8"), '{"attempt":1}')
        finally:
            config.ACCOUNT_STATE_NAMESPACE = previous_namespace

    def test_invalid_namespace_fails_closed(self):
        previous_namespace = config.ACCOUNT_STATE_NAMESPACE
        try:
            config.ACCOUNT_STATE_NAMESPACE = "not-a-valid-hash"
            with self.assertRaises(ValueError):
                config._account_state_path("pending_orders.json")
        finally:
            config.ACCOUNT_STATE_NAMESPACE = previous_namespace

    def test_guarded_local_binder_archives_old_identity_and_sets_new_namespace(self):
        diagnostics = Path(config.__file__).resolve().parent / "backtesting" / "diagnostics"
        probe_path = diagnostics / "tarea44_bind_demo_readonly.py"
        spec = importlib.util.spec_from_file_location("tarea44_bind_demo_readonly_test", probe_path)
        probe = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(probe)

        old_login = int(config.EXPECTED_ACCOUNT_LOGIN)
        new_login = old_login + 1000
        namespace = config.account_state_namespace("ICMarketsSC-Demo", new_login)
        with tempfile.TemporaryDirectory() as directory:
            temporary_config = Path(directory) / "config.py"
            old_state = Path(directory) / "demo_test_state.json"
            old_state.write_text('{"attempt":1}', encoding="utf-8")
            temporary_config.write_text(
                "PREVIOUS_DEMO_ACCOUNT_LOGIN = 1\n"
                "EXPECTED_ACCOUNT_LOGIN = 1\n"
                "ACCOUNT_STATE_NAMESPACE = ''\n"
                "TRADING_MODE = 'signals'\n"
                "ALLOW_REAL_TRADING = False\n"
                "ENABLE_CONSERVATIVE_RISK = False\n",
                encoding="utf-8",
            )
            with patch.object(config, "__file__", str(temporary_config)):
                result = probe._bind_config(new_login)
            rewritten = temporary_config.read_text(encoding="utf-8")
            self.assertEqual(result, namespace)
            self.assertIn(f"PREVIOUS_DEMO_ACCOUNT_LOGIN = {old_login}", rewritten)
            self.assertIn(f"EXPECTED_ACCOUNT_LOGIN = {new_login}", rewritten)
            self.assertIn(f"ACCOUNT_STATE_NAMESPACE = '{namespace}'", rewritten)
            self.assertIn("TRADING_MODE = 'signals'", rewritten)
            self.assertIn("ALLOW_REAL_TRADING = False", rewritten)
            self.assertIn("ENABLE_CONSERVATIVE_RISK = False", rewritten)
            self.assertEqual(old_state.read_text(encoding="utf-8"), '{"attempt":1}')


if __name__ == "__main__":
    unittest.main()
