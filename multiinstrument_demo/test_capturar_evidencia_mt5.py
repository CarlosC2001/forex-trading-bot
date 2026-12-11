import unittest
from types import SimpleNamespace as S
from datetime import datetime, timezone
from capturar_evidencia_mt5 import collect, _number, SYMBOLS

class Api:
    ACCOUNT_TRADE_MODE_DEMO = 0
    def __init__(self, account=None, pos=(), orders=()):
        self.acc = account or S(trade_mode=0, server="ICMarketsSC-Demo", login=123, currency="USD")
        self.pos, self.orders = pos, orders
    def account_info(self): return self.acc
    def terminal_info(self): return S(connected=True)
    def positions_get(self): return self.pos
    def orders_get(self): return self.orders
    def symbol_info(self, name):
        return S(name=name, visible=True, select=True, volume_min=0.01, swap_mode=1, swap_long=-1.5)
    def symbol_info_tick(self, name): return S(bid=1.2, ask=1.3, time=99, time_msc=99999)

NOW = datetime(2026,11,25,tzinfo=timezone.utc)
CFG = S(EXPECTED_ACCOUNT_LOGIN=123, EXPECTED_SERVER="ICMarketsSC-Demo")

class ReadOnlyTests(unittest.TestCase):
    def test_diagnosis_collects_all_symbols(self):
        a = collect(Api(), CFG, NOW, clock_report={})
        self.assertEqual(set(a['instrumentos']), set(SYMBOLS))
        self.assertTrue(a['cuenta_demo_validada'])
        self.assertEqual(a['cantidad_posiciones_abiertas'], 0)
        self.assertEqual(a['instrumentos']['GBPUSD']['especificacion']['volume_min'], .01)
        self.assertIn('deal_clock actual y cobertura del P/L diario', a['no_acredita'])
    def test_rejects_real_account(self):
        with self.assertRaisesRegex(RuntimeError,'Cuenta DEMO'):
            collect(Api(account=S(trade_mode=1,server='ICMarketsSC-Demo',login=123,currency='USD')),CFG,NOW,clock_report={})
    def test_rejects_wrong_server(self):
        with self.assertRaises(RuntimeError):
            collect(Api(account=S(trade_mode=0,server='Other',login=123,currency='USD')),CFG,NOW,clock_report={})
    def test_rejects_wrong_login(self):
        with self.assertRaises(RuntimeError):
            collect(Api(account=S(trade_mode=0,server='ICMarketsSC-Demo',login=99,currency='USD')),CFG,NOW,clock_report={})
    def test_rejects_unreadable_positions(self):
        with self.assertRaisesRegex(RuntimeError,'posiciones'):
            collect(Api(pos=None),CFG,NOW,clock_report={})
    def test_records_exposure_counts_without_identifiers(self):
        a = collect(Api(pos=(S(),), orders=(S(),S())),CFG,NOW,clock_report={})
        self.assertEqual(a['cantidad_posiciones_abiertas'],1)
        self.assertEqual(a['cantidad_ordenes_pendientes'],2)
        self.assertNotIn('login',str(a))
    def test_numbers_fail_closed(self):
        self.assertIsNone(_number(float('nan')))
        self.assertIsNone(_number(float('inf')))
        self.assertIsNone(_number('1.2'))
if __name__=='__main__': unittest.main()
