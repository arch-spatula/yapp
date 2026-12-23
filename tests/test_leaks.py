"""손으로 짠 3판으로 지표 계산을 검증한다.

좌석은 4명: A(SB), B(BB), C(CO), D(BTN). 블라인드 100/200, 스택 20,000.
  1판: C 오픈 600 → D 3벳 1800 → A, B 폴드 → C 폴드
  2판: C 폴드, D 림프, A 컴플리트, B 체크 → 플랍 A 체크, B 베팅 300, D 콜, A 폴드
       → 턴·리버 체크 → 쇼다운에서 D(AA) 승
  3판: C 오픈 500 → D, A 폴드, B 콜 → 플랍 B 체크, C C벳 600, B 폴드
"""

import unittest

from pokerkit import HandHistory

from analysis.leaks import analyze, drill_weights
from simulations.hand import chip_divmod

HEADER = """variant = 'NT'
ante_trimming_status = false
antes = [0, 0, 0, 0]
blinds_or_straddles = [100, 200, 0, 0]
min_bet = 200
starting_stacks = [20000, 20000, 20000, 20000]
players = ['A', 'B', 'C', 'D']
"""
DEAL = "'d dh p1 2c3d', 'd dh p2 4h5s', 'd dh p3 7c8d', 'd dh p4 AsAh', "
HANDS = [
    "'p3 cbr 600', 'p4 cbr 1800', 'p1 f', 'p2 f', 'p3 f'",
    "'p3 f', 'p4 cc', 'p1 cc', 'p2 cc', 'd db KcQd9h', 'p1 cc', 'p2 cbr 300', 'p4 cc', 'p1 f', "
    "'d db 2s', 'p2 cc', 'p4 cc', 'd db Th', 'p2 cc', 'p4 cc', 'p2 sm 4h5s', 'p4 sm AsAh'",
    "'p3 cbr 500', 'p4 f', 'p1 f', 'p2 cc', 'd db KcQd9h', 'p2 cc', 'p3 cbr 600', 'p2 f'",
]


def hand(actions: str) -> HandHistory:
    return HandHistory.loads(HEADER + f"actions = [{DEAL}{actions}]\n", divmod=chip_divmod)


class LeakStatsTest(unittest.TestCase):
    def setUp(self):
        self.stats = analyze([hand(a) for a in HANDS])

    def assertCounts(self, player, stat, opportunities, hits):
        self.assertEqual(self.stats[player].counts[stat], [opportunities, hits], f"{player} {stat}")

    def test_preflop(self):
        for player, vpip, pfr in [("A", 1, 0), ("B", 1, 0), ("C", 2, 2), ("D", 2, 1)]:
            self.assertCounts(player, "VPIP", 3, vpip)
            self.assertCounts(player, "PFR", 3, pfr)
        self.assertCounts("C", "VPIP@CO", 3, 2)
        self.assertCounts("B", "VPIP@BB", 3, 1)  # 2판 체크는 VPIP가 아니다

    def test_three_bet(self):
        self.assertCounts("D", "3벳", 2, 1)  # 1판 3벳, 3판 폴드
        self.assertCounts("A", "3벳", 1, 0)  # 1판은 레이즈 두 번을 마주해 기회가 아니다
        self.assertCounts("B", "3벳", 1, 0)
        self.assertCounts("C", "3벳에 폴드", 1, 1)

    def test_cbet(self):
        self.assertCounts("C", "C벳", 1, 1)
        self.assertCounts("B", "C벳에 폴드", 1, 1)
        self.assertCounts("B", "C벳", 0, 0)  # 2판은 프리플랍 레이즈가 없어 C벳이 아니다

    def test_showdown_and_aggression(self):
        self.assertCounts("A", "WTSD", 1, 0)
        self.assertCounts("B", "WTSD", 2, 1)
        self.assertCounts("C", "WTSD", 1, 0)
        self.assertCounts("D", "WTSD", 1, 1)
        self.assertCounts("D", "W$SD", 1, 1)
        self.assertCounts("B", "W$SD", 1, 0)
        self.assertEqual((self.stats["B"].aggressive, self.stats["B"].calls), (1, 0))
        self.assertEqual((self.stats["D"].aggressive, self.stats["D"].calls), (0, 1))

    def test_split_pot_counts_as_won_at_showdown(self):
        # 보드 스트레이트로 A와 B가 팟을 나눠 가진다.
        chop = hand("'p3 f', 'p4 f', 'p1 cbr 400', 'p2 cc', 'd db 9sTdJh', 'p1 cc', 'p2 cc', 'd db Qc', "
                    "'p1 cc', 'p2 cc', 'd db Kd', 'p1 cc', 'p2 cc', 'p1 sm 2c3d', 'p2 sm 4h5s'")
        stats = analyze([chop])
        self.assertEqual(stats["A"].counts["W$SD"], [1, 1])
        self.assertEqual(stats["B"].counts["W$SD"], [1, 1])

    def test_results_sum_to_zero(self):
        self.assertAlmostEqual(sum(s.net_bb for s in self.stats.values()), 0)
        # 1판: A 100 + B 200 + C 600 = +900
        # 2판: 팟 1,200(프리플랍 600 + 플랍 300·300) 중 D가 낸 500을 빼면 +700
        self.assertEqual(self.stats["D"].net_bb, (900 + 700) / 200)


class BetSizeAndDelayedCbetTest(unittest.TestCase):
    def test_bet_sizes(self):
        stats = analyze([hand(a) for a in HANDS])
        self.assertEqual(stats["B"].bet_sizes[1], [50.0])  # 2판: 팟 600에 300
        self.assertAlmostEqual(stats["C"].bet_sizes[1][0], 600 / 1100 * 100)  # 3판: 팟 1,100에 C벳 600
        self.assertEqual(stats["C"].counts["딜레이드 C벳"], [0, 0])  # 플랍에 이미 C벳했다

    def test_delayed_cbet(self):
        # C 오픈 500, B 콜 → 플랍 둘 다 체크 → 턴 B 체크, C 800 베팅, B 폴드
        delayed = hand("'p3 cbr 500', 'p4 f', 'p1 f', 'p2 cc', 'd db KcQd9h', 'p2 cc', 'p3 cc', "
                       "'d db 2s', 'p2 cc', 'p3 cbr 800', 'p2 f'")
        stats = analyze([delayed])
        self.assertEqual(stats["C"].counts["C벳"], [1, 0])
        self.assertEqual(stats["C"].counts["딜레이드 C벳"], [1, 1])
        self.assertAlmostEqual(stats["C"].bet_sizes[2][0], 800 / 1100 * 100)
        self.assertEqual(stats["B"].counts["딜레이드 C벳"], [0, 0])


if __name__ == "__main__":
    unittest.main()


class DrillWeightsTest(unittest.TestCase):
    """스팟 문제가 더 자주 낼 누수의 실수 수."""

    def test_counts_mistakes(self):
        hands = [
            # A(SB)가 콜러 없는 C의 오픈에 플랫(실수), 플랍 체크콜 뒤 턴에 노메이드(2c3d)로 C 앞에서 먼저 벳(실수)
            hand("'p3 cbr 500', 'p4 f', 'p1 cc', 'p2 f', 'd db KcQd9h', 'p1 cc', 'p3 cbr 600', 'p1 cc', "
                 "'d db 8s', 'p1 cbr 1000', 'p3 f'"),
            # C가 오픈했다가 3벳에 폴드(1판). 기회 2번 중 1번은 접어도 된다
            hand(HANDS[0]),
            hand("'p3 cbr 600', 'p4 cbr 1800', 'p1 f', 'p2 f', 'p3 cc', 'd db KcQd9h', 'p3 cc', 'p4 cc', "
                 "'d db 2s', 'p3 cc', 'p4 cc', 'd db Th', 'p3 cc', 'p4 cc', 'p3 sm 7c8d', 'p4 sm AsAh'"),
        ]
        weights = drill_weights(hands, "A")
        self.assertEqual((weights["sb_open"], weights["lead"]), (1, 1))
        self.assertAlmostEqual(weights["facing_bet"], 600 / 1800)  # 플랍 벳(팟 1200에 600)에 콜: 허용 폴드 1/3만큼 덜 접었다
        self.assertEqual(drill_weights(hands, "C")["vs_3bet"], 0.0)
        self.assertEqual(drill_weights(hands[1:2], "C")["vs_3bet"], 0.5)

    def test_river_bluff_into_caller(self):
        # A(SB)가 플랍 벳을 콜받고, 리버에 노메이드(2c3d)로 팟 1600에 1200을 벳해 콜받았다: 본전이면 4/7까지 콜받아도 된다
        bluff = hand("'p3 f', 'p4 f', 'p1 cbr 400', 'p2 cc', 'd db KcQd9h', 'p1 cbr 400', 'p2 cc', 'd db 8s', 'p1 cc', 'p2 cc', "
                     "'d db Th', 'p1 cbr 1200', 'p2 cc', 'p1 sm 2c3d', 'p2 sm 4h5s'")
        self.assertAlmostEqual(drill_weights([bluff], "A")["river_bluff"], 1 - 1600 / 2800)
        self.assertEqual(drill_weights([bluff], "B")["river_bluff"], 0)
