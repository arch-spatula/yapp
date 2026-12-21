import unittest

from simulations.postflop import Post, options, play, score
from simulations.range_table import range_view

LINE = "line=f,f,f,f,f,r,f,f,c"  # 9인: CO 오픈, BB 콜 → 플랍은 BB 먼저
FLOP = LINE + "&board=Ah,7c,2d"


def hand(text):
    return score(text.split())


class RunoutTest(unittest.TestCase):
    def test_flop_runouts_use_every_card_evenly(self):
        # 플랍에서 센 턴·리버에 남은 카드가 정확히 두 번씩(턴 한 번, 리버 한 번) 나온다. 예전엔 무작위 40개라
        # Q♠T♣6♦에서 J가 나오는 런아웃이 33%(실제 16%)여서 K9의 것샷이 두 배로 맞았다
        from collections import Counter
        from simulations.postflop import runouts, versus
        board = ("6d", "Tc", "Qs")
        counts = Counter(c for run in runouts(board).runs for c in run)
        self.assertEqual(set(counts.values()), {2})
        self.assertEqual(len(counts), 49)
        k9_vs_set = versus([("K9o", ("Ks", "9c"), 1.0)], [("66", ("6h", "6c"), 1.0)], runouts(board))["K9o"]
        self.assertAlmostEqual(k9_vs_set, 0.154, delta=0.03)  # 턴·리버 990가지를 다 센 값 0.154


class ScoreTest(unittest.TestCase):
    def test_hand_order(self):
        order = ["As Ks Qs Js Ts 2d 3c",  # 스트레이트 플러시
                 "9h 9d 9s 9c 2d 3c 4h",  # 포카드
                 "9h 9d 9s 2c 2d 3c 4h",  # 풀하우스
                 "Ah Kh Qh Jh 9h 2d 3c",  # 플러시
                 "Ah 2d 3c 4s 5h Kd Qc",  # 휠 스트레이트
                 "Kh Kd Kc 2s 7h 9d Jc",  # 트립스
                 "Ah Ad Kc Ks 2h 3d 7c",  # 투페어
                 "Ah Ad 9c 8s 2h 3d 7c",  # 원페어
                 "Ah Qd 9c 8s 2h 3d 7c"]  # 하이카드
        scores = [hand(h) for h in order]
        self.assertEqual(scores, sorted(scores, reverse=True))

    def test_kickers_and_best_five(self):
        self.assertGreater(hand("Ah Ad Kc 8s 2h 3d 7c"), hand("Ah Ad Qc 8s 2h 3d 7c"))  # 키커
        self.assertEqual(hand("Ah Ad Kc Ks 7h 2d 2c"), hand("Ah Ad Kc Ks 7h 3d 3c"))  # 세 번째 페어는 안 쓰고 키커 7
        self.assertGreater(hand("6h 2d 3c 4s 5h Kd Qc"), hand("Ah 2d 3c 4s 5h Kd Qc"))  # 6 하이 > 휠


class EngineTest(unittest.TestCase):
    def post(self):
        return Post(["BB", "CO"], {"BB": 97.5, "CO": 97.5}, 6.5)

    def test_check_check_needs_next_card(self):
        p = self.post()
        history, actor, end = play(p, ["x", "x"], 3)
        self.assertIsNone(actor)
        self.assertIn("턴 카드", end)
        history, actor, _ = play(self.post(), ["x", "x"], 4)
        self.assertEqual((actor, len(history)), ("BB", 2))

    def test_bet_sizes_and_custom(self):
        p = self.post()
        labels = [o["label"] for o in options(p, "BB")]
        self.assertIn("벳 50% 3.2", labels)
        self.assertIn("올인 97.5", labels)
        history, actor, _ = play(p, ["b3", "b12", "c"], 3)  # 직접 넣은 금액: 벳 3, 레이즈 12, 콜
        self.assertEqual([h["token"] for h in history], ["b3", "b12", "c"])
        self.assertEqual(p.pot, 6.5 + 24)

    def test_invalid_amount_stops(self):
        history, actor, _ = play(self.post(), ["b3", "b4"], 3)  # 최소 레이즈(6)보다 작다
        self.assertEqual((len(history), actor), (1, "CO"))

    def test_fold_and_all_in(self):
        _, actor, end = play(self.post(), ["b3", "f"], 3)
        self.assertIn("BB이(가)", end)
        _, actor, end = play(self.post(), ["a", "c"], 3)
        self.assertIsNone(actor)
        self.assertIn("쇼다운", end)


class PostflopViewTest(unittest.TestCase):
    def test_flop_actor_and_sizes(self):
        data = range_view(FLOP)
        self.assertEqual((data["actor"], data["street"]), ("BB", "플랍"))
        self.assertTrue(any(s["best"] for s in data["bet_sizes"]))
        self.assertIn("ranges", data)  # 보드 분석은 지금 레인지로 한다
        f = data["strategy"]
        self.assertTrue(all(0 <= v["raise"] + v["call"] <= 1.001 for v in f.values()))

    def test_without_board_preflop_end_hint(self):
        data = range_view(LINE)
        self.assertIsNone(data["actor"])
        self.assertIn("플랍 카드를 고르면", data["end"])
        self.assertEqual(data["need"], [0, 1, 2])  # 트리에서 플랍 세 장을 고르게 한다
        self.assertEqual(range_view(FLOP + "&post=x,x")["need"], [3])  # 플랍이 끝나면 턴 한 장
        self.assertEqual(range_view(FLOP)["need"], [])

    def test_actions_narrow_ranges(self):
        before = range_view(FLOP)["ranges"]["BB"]
        after = range_view(FLOP + "&post=x")["ranges"]["BB"]  # BB가 체크하면 A(탑페어) 비중이 줄어든다
        aces = lambda r: sum(w for h, w in r.items() if h[0] == "A") / sum(r.values())
        self.assertLess(aces(after), aces(before))

    def test_strong_hand_values_on_river(self):
        river = LINE + "&board=Ah,7c,2d,Ks,3h&post=x,x,x,x&hold=BB:"
        sets = range_view(river + "77")  # 셋은 벳 EV가 체크 EV보다 크다
        ev = sets["post_ev"]["77"]
        self.assertGreater(ev[0], ev[1])
        self.assertGreater(sets["strategy"]["77"]["raise"], 0.5)

    def test_facing_bet_calls_with_more_than_folds(self):
        data = range_view(FLOP + "&post=x,b3.2&hold=BB:A5s")  # 탑페어는 반 팟 벳에 폴드하지 않는다
        f = data["strategy"]["A5s"]
        self.assertGreater(f["raise"] + f["call"], 0.5)

    def test_deep_all_in_not_recommended(self):
        data = range_view(FLOP + "&post=x&hold=CO:AKs")  # 팟 6.5에 스택 97.5: 올인은 추천하지 않는다
        best = next(s for s in data["bet_sizes"] if s["best"])
        self.assertNotIn("올인", best["label"])
        self.assertIn("추천 제외", data["bet_sizes"][-1]["label"])

    def test_unknown_suits_assume_rainbow(self):
        data = range_view(LINE + "&board=J?,8?,6?")  # 숫자만 기억날 때도 액션을 이어간다
        self.assertEqual(data["actor"], "BB")
        self.assertEqual(data["assumed"], ["Js", "8h", "6d"])
        self.assertEqual(range_view(LINE + "&board=Js,8?,6s")["assumed"], ["Js", "8h", "6s"])  # 있는 무늬는 피한다
        self.assertEqual(range_view(LINE + "&board=J?,??,6?")["need"], [0, 1, 2])  # 숫자를 모르면 고르게 한다

    def test_exact_suits_change_draws(self):
        q = LINE + "&board=Ah,7h,2d&post=x&hold=CO:"
        hearts = range_view(q + "KhQh")  # 무늬를 정하면 플러시 드로우가 보인다
        spades = range_view(q + "KsQs")
        self.assertEqual(hearts["analysis"]["players"]["CO"]["categories"]["draw"], 100)
        self.assertEqual(spades["analysis"]["players"]["CO"]["categories"]["draw"], 0)
        self.assertGreater(hearts["analysis"]["players"]["CO"]["equity"], spades["analysis"]["players"]["CO"]["equity"])
        self.assertEqual(hearts["ranges"]["CO"], {"KQs": 0.25})  # 표에는 클래스(콤보 4개 중 1개)로 보인다
        self.assertIn("KQs", hearts["strategy"])
        unknown = range_view(q + "KQs")  # 무늬를 모르면 클래스 전체
        self.assertAlmostEqual(unknown["analysis"]["players"]["CO"]["categories"]["draw"], 25, delta=3)  # 하트 1/4(표본)

    def test_combo_on_board_is_dropped(self):
        data = range_view(LINE + "&board=Ah,7h,2d&hold=CO:AhKh")  # 보드의 A♥와 겹치면 모른다고 본다
        self.assertGreater(len(data["ranges"]["CO"]), 1)
        data = range_view(LINE + "&board=J?,8?,6?&hold=BB:JsTs")  # 무늬를 채울 때 들고 있는 카드는 피한다
        self.assertNotIn("Js", data["assumed"])

    def test_view_and_custom(self):
        data = range_view(FLOP + "&view=b5.5")  # 팟(오픈 2 + 콜 2 + SB 0.5 + 앤티 1) 크기 벳
        self.assertEqual(data["view"], "b5.5")
        data = range_view(FLOP + "&post=b5")  # 직접 넣은 벳 5
        self.assertEqual(data["post_history"][0]["label"], "벳 5")
        self.assertEqual(data["actor"], "CO")


if __name__ == "__main__":
    unittest.main()
