import unittest

from simulations import tagging


class TaggingTest(unittest.TestCase):
    def test_readable_actions(self):
        names = ["SB", "BB", "LJ", "HJ", "CO", "BTN"]
        actions = ["d dh p1 ????", "p3 cbr 500", "p4 f", "p5 f", "p6 cc", "p1 f", "p2 cc", "d db Ks7d2c",
                   "p2 cc", "p3 cbr 600", "p6 f", "p2 cc", "d db 3h", "p2 cc", "p3 cc", "d db 9s", "p2 cc", "p3 cc",
                   "p2 sm AhKh", "p3 sm 7c7h"]
        streets, shown = tagging.readable(actions, names)
        self.assertEqual([s["street"] for s in streets], ["프리플랍", "플랍", "턴", "리버"])
        self.assertEqual(streets[0]["acts"][0], {"seat": "LJ", "text": "레이즈 2.5"})
        self.assertEqual(streets[0]["acts"][3], {"seat": "BTN", "text": "콜 2.5"})
        self.assertEqual(streets[1]["board"], ["Ks", "7d", "2c"])
        self.assertEqual([a["text"] for a in streets[1]["acts"]], ["체크", "벳 3", "폴드", "콜 3"])
        self.assertEqual(shown, {"BB": ["Ah", "Kh"], "LJ": ["7c", "7h"]})

    def test_quiz_has_hands_and_answer(self):
        q = tagging.make_tag_quiz(1)
        self.assertEqual(len(q["hands"]), tagging.HANDS)
        a = q["answer"]
        self.assertIn(a["base"], [s["label"] for s in q["styles"]])
        self.assertEqual(a["group"], next(s["group"] for s in q["styles"] if s["label"] == a["base"]))
        self.assertEqual(a["stats"]["hands"], tagging.HANDS)
        self.assertTrue(all(h["target"] in {x["seat"] for s in h["streets"] for x in s["acts"]} for h in q["hands"]))
        self.assertEqual({h["target"] for h in q["hands"]}, {"SB", "BB", "LJ", "HJ", "CO", "BTN"})  # 버튼이 돌아 모든 포지션을 친다
