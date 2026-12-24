import unittest

import simulations.range_table as rt
from bots.ranges import RANGES, combos, parse
from bots.styles import PUSH
from simulations.human import position
from simulations.preflop_solver import build, decision, exploitability, hand_weights, solve, terminal


def kuhn():
    """쿤 포커: J·Q·K 중 한 장씩, 앤티 1, 벳 1. 0번의 균형 가치는 −1/18이다."""
    n = 3
    weights = [[0.0 if i == j else 1.0 for j in range(n)] for i in range(n)]

    def show(pot, inv0, inv1):
        win = [[1.0 if i > j else 0.0 for j in range(n)] for i in range(n)]
        return terminal(weights, [[w * pot - inv0 for w in row] for row in win],
                        [[(1 - w) * pot - inv1 for w in row] for row in win])

    def fold(pay0, pay1):
        return terminal(weights, [[pay0] * n] * n, [[pay1] * n] * n)

    check_bet = decision(0, ["f", "c"], [fold(-1, 1), show(4, 2, 2)], n)
    after_check = decision(1, ["k", "b"], [show(2, 1, 1), check_bet], n)
    after_bet = decision(1, ["f", "c"], [fold(1, -1), show(4, 2, 2)], n)
    return decision(0, ["k", "b"], [after_check, after_bet], n), weights


class KuhnTest(unittest.TestCase):
    def test_converges_to_known_value(self):
        root, weights = kuhn()
        priors = ([1.0] * 3, [1.0] * 3)
        solve(root, priors, 2000)
        value, exploit = exploitability(root, priors, weights)
        self.assertAlmostEqual(value, -1 / 18, delta=0.002)
        self.assertLess(exploit, 0.002)
        # 1번은 K를 받으면 벳에 늘 콜하고, J를 받으면 늘 폴드한다
        call = root.children[1].average(3)[1]
        self.assertGreater(call[2], 0.99)
        self.assertLess(call[0], 0.01)


class PushFoldTest(unittest.TestCase):
    def test_matches_fitted_push_range(self):
        """10BB에서 SB 올인·폴드 대 BB 콜·폴드를 풀면 레인지 표의 푸시 레인지(fit_push)와 거의 같다."""
        seats = [rt.Seat(position(i, 9), rt.range_key(i, 9), i, 10, rt.DEFAULT_READ) for i in range(9)]
        t = rt.deal(seats, "bb")
        rt.play(t, ["f"] * 7, lambda t, a: PUSH)
        weights = hand_weights()
        priors = ([1.0] * 169, [1.0] * 169)
        root = build(t, (seats[0], seats[1]), PUSH, ({"f", "a"}, {"f", "c"}), weights, priors)
        solve(root, priors, 150)
        self.assertLess(exploitability(root, priors, weights)[1], 0.01)
        pushes = {h for h, f in zip(rt.GRID_HANDS, root.average(169)[root.actions.index("a")]) if f > 0.5}
        fitted = rt.fit_push(t, seats[0], parse(RANGES["short"]["push"]), True)
        self.assertLessEqual(sum(map(combos, pushes ^ fitted)), 8)


if __name__ == "__main__":
    unittest.main()
