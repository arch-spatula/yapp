"""게임 끝 누수 조정 제안: 상대 구성 계산, 제안·반영, 퀴즈가 반영값을 따르는지."""

import tempfile
import unittest
from collections import Counter
from pathlib import Path
from unittest import mock

from analysis import tuning
from simulations import quiz
from tests.test_leaks import hand

BASE = ["TAG", "LAG", "BALANCED_REG", "NIT+TRAPPER"]


class TuningTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        patcher = mock.patch.object(tuning, "TUNING", Path(folder.name) / "tuning.json")
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_lineup(self):
        self.assertEqual(Counter(tuning.lineup(BASE, 20, {}, False)), Counter({t: 5 for t in BASE}))  # 누수가 없으면 고르게
        # SB 플랫만 있으면 SHIFT(30%)만큼 벌주는 성향(이 구조에선 균형형·LAG)에게 옮긴다
        counts = Counter(tuning.lineup(BASE, 20, {"sb_open": 3, "vs_3bet": 0, "facing_bet": 0, "lead": 0}, False))
        self.assertEqual(sum(counts.values()), 20)
        self.assertEqual((counts["TAG"], counts["NIT+TRAPPER"]), (4, 4))
        self.assertEqual(counts["LAG"] + counts["BALANCED_REG"], 12)
        # 포스트플랍 벳에 덜 접으면 밸류 위주 성향, 더 접으면 블러프가 많은 성향을 늘린다
        under = Counter(tuning.lineup(BASE, 20, {"facing_bet": 2}, False))
        over = Counter(tuning.lineup(BASE, 20, {"facing_bet": 2}, True))
        self.assertGreater(under["NIT+TRAPPER"], over["NIT+TRAPPER"])
        self.assertGreater(over["LAG"], under["LAG"])

    def test_propose_and_apply(self):
        # A(SB)가 콜러 없는 오픈에 플랫한 판
        flat = hand("'p3 cbr 500', 'p4 f', 'p1 cc', 'p2 f', 'd db KcQd9h', 'p1 cc', 'p3 cc', 'd db 8s', 'p1 cc', 'p3 cc', "
                    "'d db 2d', 'p1 cc', 'p3 cc', 'p1 sm 2c3d', 'p3 sm 7c8d'")
        proposal = tuning.propose([flat], [[flat]], "A", "leak-practice", BASE, 20)
        self.assertEqual(proposal["games"], 2)
        sb = next(l for l in proposal["leaks"] if l["key"] == "sb_open")
        self.assertEqual((sb["game"], sb["recent"], sb["quiz_old"], sb["quiz_new"]), (1, 2, None, 60))
        self.assertEqual(len(proposal["opponents"]), 20)
        self.assertEqual({r["style"] for r in proposal["lineup"]}, {"TAG", "LAG", "균형형 레귤러(근사)", "닛 + 트래퍼"})
        tuning.apply(proposal)
        saved = tuning.load()
        self.assertEqual(saved["quiz"]["sb_open"], 2)
        self.assertEqual(saved["opponents"]["leak-practice"], proposal["opponents"])
        self.assertEqual(quiz.leak_weights(), saved["quiz"])  # 퀴즈는 반영한 값을 따른다
        again = tuning.propose([flat], [], "A", "leak-practice", BASE, 20)
        self.assertEqual(next(l for l in again["leaks"] if l["key"] == "sb_open")["quiz_old"], 60)

    def test_ask_in_terminal(self):
        proposal = tuning.propose([], [], "A", "leak-practice", BASE, 20)
        with mock.patch("builtins.input", return_value=""), mock.patch("builtins.print") as shown:
            self.assertFalse(tuning.ask(proposal))  # Enter만 누르면 반영하지 않는다
        self.assertIn("누수 조정 제안", shown.call_args_list[0].args[0])
        self.assertEqual(tuning.load(), {})
        with mock.patch("builtins.input", return_value="Y"), mock.patch("builtins.print"):
            self.assertTrue(tuning.ask(proposal))
        self.assertEqual(tuning.load()["opponents"]["leak-practice"], proposal["opponents"])
