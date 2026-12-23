import unittest

from simulations.equity import HANDS
from simulations.realization import CONTEXTS, _table, realization


class RealizationTest(unittest.TestCase):
    def test_table_covers_every_context_and_hand(self):
        table = _table()
        self.assertEqual(set(table), set(CONTEXTS))
        self.assertTrue(all(set(t) == set(HANDS) for t in table.values()))

    def test_strong_hands_realize_more(self):
        # 봇끼리 친 값이라도 AA는 72o보다 많이 실현하고, 3벳 팟 콜러는 레이저보다 덜 실현한다
        for context in CONTEXTS:
            pot, role, side = context.split(".")
            self.assertGreater(realization("AA", pot, role, side), realization("72o", pot, role, side), context)
        self.assertLess(realization("KTs", "3bp", "caller", "OOP"), realization("KTs", "3bp", "raiser", "OOP"))
