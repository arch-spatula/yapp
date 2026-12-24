import random
import unittest

from simulations.postflop_solver import Solver, backdoor_tier, bucket, draw_tier, made_tier


class BucketTest(unittest.TestCase):
    def test_made_tiers(self):
        self.assertEqual(made_tier(("Kh", "Qd"), ("Ks", "7c", "2d")), 5)  # 탑페어 강한 키커
        self.assertEqual(made_tier(("Kh", "9d"), ("Ks", "7c", "2d")), 4)  # 탑페어 약한 키커
        self.assertEqual(made_tier(("Ah", "Ad"), ("Ks", "7c", "2d")), 5)  # 오버페어
        self.assertEqual(made_tier(("7h", "6d"), ("Ks", "7c", "2d")), 3)  # 미들 페어
        self.assertEqual(made_tier(("Ah", "Qd"), ("Ks", "7c", "2d")), 1)  # A하이
        self.assertEqual(made_tier(("7h", "7d"), ("Ks", "7c", "2d")), 7)  # 셋
        self.assertEqual(made_tier(("Qh", "Jh"), ("As", "Kc", "Td", "4h", "2s")), 8)  # 스트레이트
        self.assertEqual(made_tier(("3h", "2d"), ("As", "Kc", "Qd", "Jh", "Ts")), 0)  # 보드 스트레이트는 내 것이 아니다

    def test_draw_tiers(self):
        self.assertEqual(draw_tier(("Ah", "5h"), ("Kh", "9h", "2c")), 3)  # 넛 플러시 드로우
        self.assertEqual(draw_tier(("6h", "5h"), ("Kh", "9h", "2c")), 2)  # 넛이 아닌 플러시 드로우
        self.assertEqual(draw_tier(("8d", "7c"), ("9s", "6h", "2c")), 2)  # 양방향
        self.assertEqual(draw_tier(("Ad", "5c"), ("4s", "3h", "Kc")), 1)  # A543: 2만 아웃(거트샷)
        self.assertEqual(draw_tier(("6d", "5c"), ("4s", "3h", "Kc")), 2)  # 6543: 7과 2가 아웃
        self.assertEqual(draw_tier(("Kd", "Qc"), ("9s", "Th", "2c")), 1)  # K Q T 9: J만 아웃
        self.assertEqual(draw_tier(("Qd", "Jc"), ("9s", "Th", "2c")), 2)  # Q J T 9: K와 8 아웃
        self.assertEqual(draw_tier(("Kd", "4c"), ("9s", "Th", "2c")), 0)
        self.assertEqual(bucket(("Ah", "5h"), ("Kh", "9h", "2c", "3d", "7s")), (1, 0, 0, 0))  # 리버는 드로우가 없다(A하이)

    def test_ace_kicker_and_backdoors(self):
        self.assertEqual(bucket(("Ah", "5h"), ("Kh", "9c", "2d"))[:2], (1, 0))  # A하이 약한 키커
        self.assertEqual(bucket(("Ah", "Qd"), ("Kh", "9c", "2d"))[:2], (1, 1))  # A하이 강한 키커
        self.assertEqual(backdoor_tier(("Ah", "5h"), ("Kh", "9c", "2d")), 2)  # 넛 백도어 플러시
        self.assertEqual(backdoor_tier(("8h", "3h"), ("Kh", "Tc", "2d")), 1)  # 넛이 아닌 백도어 플러시
        self.assertEqual(backdoor_tier(("8d", "3c"), ("Kh", "Ts", "2d")), 0)
        self.assertEqual(backdoor_tier(("7d", "6c"), ("Kh", "8s", "2d")), 1)  # 6·7·8 백도어 스트레이트
        self.assertEqual(bucket(("Ah", "5h"), ("Kh", "9c", "2d", "3s"))[3], 0)  # 턴부터는 백도어가 없다


class RiverToyTest(unittest.TestCase):
    def test_bluff_and_call_frequencies(self):
        """리버, 팟 1·벳 1. OOP는 셋(77, 3콤보) 또는 에어(65s, 4콤보), IP는 블러프캐처(QQ).
        균형: 블러프 : 밸류 = 1 : 2라서 65s는 1.5/4 = 37.5% 벳, QQ는 50% 콜."""
        solver = Solver(1.0, 10.0, ({"77": 1.0, "65s": 1.0}, {"QQ": 1.0}), board=("As", "Ks", "7c", "4h", "2d"),
                        sizes={3: 1.0}, aggression=1)
        solver.train(30000, seed=1)
        air = bucket(("6s", "5s"), solver.board)
        catcher = bucket(("Qh", "Qd"), solver.board)
        bluff = solver.average((3, air, ""), 2)[1]
        call = solver.average((3, catcher, "b"), 2)[1]
        self.assertAlmostEqual(bluff, 0.375, delta=0.06)
        self.assertAlmostEqual(call, 0.5, delta=0.08)
        self.assertGreater(solver.average((3, bucket(("7s", "7h"), solver.board), ""), 2)[1], 0.95)
        # 77은 늘 이기므로 쇼다운 몫이 1이고, 벳이 콜을 받는 만큼 팟보다 더 번다(보너스 > 0)
        eqr, _, share, value, _ = solver.realization(0, "77", 300, random.Random(2))
        self.assertEqual(share, 1.0)
        self.assertGreater(value - share, 0.2)
        self.assertAlmostEqual(eqr, value, places=6)


if __name__ == "__main__":
    unittest.main()
