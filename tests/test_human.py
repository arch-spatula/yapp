import itertools
import random
import unittest

from simulations.hand import play_hand
from simulations.human import HumanPlayer
from simulations.tournament import load_structure, make_bots, run_tournament


def scripted(*first, then="c"):
    """처음엔 first를 차례로, 그 뒤로는 then을 계속 입력하는 사람."""
    answers = itertools.chain(first, itertools.repeat(then))
    lines = []
    return HumanPlayer("나", ask=lambda prompt: next(answers), say=lines.append), lines


class HumanPlayerTest(unittest.TestCase):
    def test_invalid_input_is_asked_again(self):
        human, lines = scripted("뭐지", "r 1")
        rng = random.Random(0)
        bots = list(make_bots(5, rng).values())
        play_hand([human] + bots, (20000,) * 6, 100, 200, 0, rng, ["나"] + [f"봇{i}" for i in range(5)])
        text = "\n".join(lines)
        self.assertIn("입력을 다시 확인해 주세요", text)
        self.assertIn("할 수 없는 액션입니다", text)
        self.assertIn("내 카드", text)
        self.assertIn("판 종료", text)

    def play_tournament(self, reentry_answer):
        human = HumanPlayer("나", ask=lambda p: reentry_answer if "[y/n]" in p else "c", say=lambda line: None)
        structure = load_structure("simulations/structures/free-daily-rebuy-addon.toml")
        rng = random.Random(2)
        bots = make_bots(17, rng)
        bots["나"] = human
        record = []
        result = run_tournament(structure, bots, rng, record=record)
        self.assertEqual(sorted(result.places.values()), list(range(1, 19)))
        self.assertTrue(any("나" in hh.players for hh in record))
        return result

    def test_human_reentry_answer_is_respected(self):
        self.assertEqual(self.play_tournament("y").entries["나"], 3)
        self.assertEqual(self.play_tournament("n").entries["나"], 1)

if __name__ == "__main__":
    unittest.main()
