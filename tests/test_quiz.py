import json
import random
import tempfile
import unittest
from pathlib import Path

from simulations import postflop, quiz


class QuizTest(unittest.TestCase):
    def test_spots_have_answer_and_mixed_statements(self):
        for seed in range(4):
            spot = quiz.make_spot(seed)
            self.assertIn(spot["hero"], [s["name"] for s in spot["seats"]])
            self.assertEqual(len(spot["combo"]), 4)
            self.assertFalse({spot["combo"][:2], spot["combo"][2:]} & set(spot["board"]))  # 내 카드와 보드는 겹치지 않는다
            freq = spot["answer"]["freq"]
            self.assertEqual({c["key"] for c in spot["choices"]}, set(freq))
            self.assertAlmostEqual(sum(freq.values()), 1, places=1)
            self.assertEqual(spot["answer"]["best"], max(freq, key=freq.get))
            truths = [s["truth"] for s in spot["statements"]]
            self.assertIn(True, truths)  # 정답과 오답이 섞여 나온다
            self.assertIn(False, truths)
            self.assertIn(spot["class"], spot["answer"]["chart"])  # 해설의 레인지 표에 내 핸드가 있다
            self.assertGreater(len(spot["answer"]["chart"]), 1)
            if spot["board"]:
                self.assertIn(spot["street"], ("플랍", "턴", "리버"))
                self.assertIsNotNone(spot["answer"]["category"])

    def test_short_spots_are_push_fold_preflop(self):
        # 푸시폴드만: 이 테이블 모든 스택이 10BB 이하라 프리플랍 푸시폴드 문제만 나온다
        for seed in range(4):
            spot = quiz.make_spot(seed, short=True)
            self.assertEqual(spot["board"], [])
            self.assertIn("푸시폴드", spot["depth_label"])
            self.assertTrue(all(2 <= v <= 10 for v in spot["state"]["base"]["stacks"].values()))

    def test_leak_spots(self):
        # 누수 연습: 실수가 있는 누수만, 그 스팟에서 문제가 나온다(이름은 spot["leak"])
        old = quiz.LEAK_SHARE
        quiz.LEAK_SHARE = 1
        try:
            for key, check in [("sb_open", lambda s: s["hero"] == "SB" and s["spot"] == "오픈을 받음"),
                               ("vs_3bet", lambda s: s["spot"].startswith("3벳을 받음")),  # 올인 3벳도 3벳이다
                               ("lead", lambda s: s["street"] in ("턴", "리버") and "f" not in {c["token"] for c in s["choices"]})]:
                spot = quiz.make_spot(0, leaks={key: 2, "facing_bet": 0})
                self.assertEqual(spot["leak"], quiz.DRILLS[key])
                self.assertTrue(check(spot), (key, spot["hero"], spot["street"], spot["spot"]))
        finally:
            quiz.LEAK_SHARE = old
        self.assertNotIn("leak", quiz.make_spot(0, short=True, leaks={"sb_open": 3}))  # 푸시폴드만이면 누수 연습을 하지 않는다

    def test_river_bluff_spot(self):
        # 리버에서 벳을 받지 않았고, 포스트플랍에서 내 벳을 누가 콜했다
        data = {"actor": "BTN", "street": "리버", "options": [{"token": "x"}, {"token": "b5"}], "history": [],
                "post_history": [{"seat": "BB", "token": "x", "street": "플랍"}, {"seat": "BTN", "token": "b3", "street": "플랍"},
                                 {"seat": "BB", "token": "c", "street": "플랍"}, {"seat": "BB", "token": "x", "street": "리버"}]}
        self.assertTrue(quiz.drill_spot("river_bluff", data))
        self.assertFalse(quiz.drill_spot("river_bluff", dict(data, actor="BB")))  # BB는 콜한 쪽이다
        self.assertFalse(quiz.drill_spot("river_bluff", dict(data, street="턴")))

    def test_statements_match_the_answer(self):
        for seed in range(10):
            spot = quiz.make_spot(seed)
            a = spot["answer"]
            for s in spot["statements"]:
                if s["text"].startswith("보드: "):
                    self.assertEqual(s["truth"], s["text"][4:] in a["texture"], s["text"])
                if s["text"].startswith("내 핸드: "):
                    self.assertEqual(s["truth"], s["text"][6:] == a["category"], s["text"])
                if "어드밴티지가" in s["text"]:  # 해설에 보이는 판정과 같다
                    key = "range" if s["text"].startswith("레인지") else "nut"
                    self.assertEqual(s["truth"], a["advantage"][key] == ("me" if "나에게" in s["text"] else "opp"), s["text"])
                if s["group"] == "벳·레이즈 이유" and s["text"].startswith(("밸류", "블러프", "세미 블러프")) and s["truth"]:
                    self.assertEqual(a["best"], "aggr")  # 벳·레이즈 유형은 정답이 공격일 때만 참
                if s["group"] == "콜·체크 이유" and s["truth"]:
                    self.assertEqual(a["best"], "passive")  # 콜·체크 이유는 정답이 콜·체크일 때만 참
            groups = [s["group"] for s in spot["statements"]]
            self.assertEqual(groups, sorted(groups, key=quiz.GROUPS.index))  # 묶음 순서대로 보인다

    def test_check_reason_for_a_draw(self):
        # 플랍 BB 7♠6♠, 보드 3♠3♣4♥에서 체크: 드로우라 프리 카드를 보는 체크가 참, 포기 체크는 거짓
        board = ["3s", "3c", "4h"]
        data = quiz.range_view("size=6&start=50&line=f,f,r,f,f,c&board=" + ",".join(board))
        self.assertEqual(data["actor"], "BB")
        tags = {text: ok for _, text, ok in quiz.statements(data, "76s", "7s6s", board, "passive", {"raise": 0.0, "call": 1.0})}
        self.assertTrue(tags["프리 카드를 보는 체크(드로우)"])
        self.assertFalse(tags["포기 체크(맞은 게 없음)"])
        self.assertTrue(tags["내 핸드: 드로우"])

    def test_range_and_nut_advantage(self):
        # CO 오픈, BB 콜. A♠K♦2♣은 CO가 레인지·넛 모두 유리, 7♥6♥5♣은 에퀴티는 비슷하고 넛은 BB(나)가 유리
        def tags(board):
            data = quiz.range_view("size=6&start=50&line=f,f,r,f,f,c&board=" + ",".join(board))
            self.assertEqual(data["actor"], "BB")
            return {text: ok for _, text, ok in quiz.statements(data, "76s", "7s6s", board, "passive", {"raise": 0.0, "call": 1.0})}
        high = tags(["As", "Kd", "2c"])
        self.assertTrue(high["레인지 어드밴티지가 상대에게 있음"])
        self.assertTrue(high["넛 어드밴티지가 상대에게 있음"])
        self.assertFalse(high["레인지 어드밴티지가 나에게 있음"])
        low = tags(["7h", "6h", "5c"])
        self.assertTrue(low["넛 어드밴티지가 나에게 있음"])
        self.assertFalse(low["레인지 어드밴티지가 나에게 있음"])
        self.assertFalse(low["레인지 어드밴티지가 상대에게 있음"])

    def test_big_bets_need_nut_advantage_and_size_is_graded_by_its_own_frequency(self):
        # CO 오픈, BB 콜, 8♠7♦2♣ BB 체크. 넛 어드밴티지는 BB(셋·투페어가 많다)라 CO는 팟보다 큰 벳을 추천받지 않는다
        base = {"size": 6, "start": 50, "info": {}}
        line, board, post = ["f", "f", "r", "f", "f", "c"], ["8s", "7d", "2c"], ["x"]
        data = quiz.range_view(quiz.query(base, line, board, post))
        self.assertEqual(data["advantage"]["nut"], "opp")
        best = next(z for z in data["bet_sizes"] if z["best"])
        self.assertNotIn("150%", best["label"])
        self.assertTrue(all("넛 어드밴티지 없음" in z["label"] for z in data["bet_sizes"] if "150%" in z["label"] or "올인" in z["label"]))
        # A♠K♥(투오버)로 25%를 고르면 그 크기의 빈도로 채점한다: 25%로 걸 때 AK는 벳이 더 많다
        spot = quiz.hero_spot(random.Random(0), base, line, board, post, data, "AsKh")
        small = next(c["token"] for c in spot["choices"] if "25%" in c["label"])
        f = spot["answer"]["size_freq"][small]
        self.assertGreater(f["aggr"], f["passive"])

    def test_set_mining_only_when_the_call_is_cheap(self):
        def truth(line, start, cls="55", combo="5h5d"):
            data = quiz.range_view(f"size=6&start={start}&line={line}")
            tags = quiz.statements(data, cls, combo, [], "passive", {"raise": 0.0, "call": 1.0})
            return next((ok for _, text, ok in tags if text.startswith("셋 마이닝")), None)  # None: 보기로 내지 않음
        self.assertTrue(truth("f,r", 100))  # 오픈 2BB 콜 = 100BB의 2%
        self.assertIs(truth("f,r", 30), None)  # 30BB의 6.7%: 보기에 없다
        self.assertIs(truth("f,r,r", 100), None)  # 3벳 6BB를 받으면 콜 6BB = 6%
        self.assertFalse(truth("f,r", 100, "KJo", "KsJd"))  # 싼 콜이라도 페어가 아니면 거짓

    def test_btn_kjo_flat_is_position_not_playability(self):
        data = quiz.range_view("size=6&start=50&line=f,f,r")  # CO 오픈 2, BTN K♠J♦
        tags = {text: ok for _, text, ok in quiz.statements(data, "KJo", "KsJd", [], "passive", data["strategy"]["KJo"])}
        self.assertFalse(tags["플레이어빌리티(수딧 핸드로 콜)"])
        self.assertTrue(tags["인 포지션이라 콜(에퀴티 실현)"])
        self.assertTrue(tags["셋 마이닝(유효 스택 5% 미만으로 페어 콜)"] is False)  # 50BB에서 2BB = 4%: 보기엔 나오지만 페어가 아니라 거짓

    def test_fold_reasons_only_when_facing(self):
        # SB가 UTG 오픈을 K♠T♦로 받는다: 폴드 이유 묶음이 생기고, 약함·도미네이트·아웃 오브 포지션이 참
        data = quiz.range_view("size=6&start=50&line=r,f,f,f")
        tags = {text: (group, ok) for group, text, ok in quiz.statements(data, "KTo", "KsTd", [], "fold", data["strategy"].get("KTo", {"raise": 0, "call": 0}))}
        self.assertEqual(tags["이 상대 레인지에 비해 너무 약해 폴드"], ("폴드 이유", True))
        self.assertTrue(tags["도미네이트 위험(같은 카드의 더 강한 핸드에 밀림)"][1])
        self.assertTrue(tags["아웃 오브 포지션이라 폴드(에퀴티 실현이 어려움)"][1])
        self.assertFalse(tags["ICM: 올인 콜이 너무 비싸 폴드"][1])  # 상금 구조 없음
        # 처음 들어가는 UTG: 받은 레이즈가 없으니 오픈할지의 폴드 이유
        opener = quiz.range_view("size=6&start=50")
        tags = {text: ok for _, text, ok in quiz.statements(opener, "72o", "7s2d", [], "fold", {"raise": 0, "call": 0})}
        self.assertTrue(tags["오픈하기엔 너무 약해 폴드(뒤에 남은 사람이 많음)"])
        self.assertNotIn("이 상대 레인지에 비해 너무 약해 폴드", tags)
        # 체크할 수 있는 자리(포스트플랍 첫 액션)엔 폴드 이유가 없다
        flop = quiz.range_view("size=6&start=50&line=f,f,r,f,f,c&board=Kh,7d,2c")
        self.assertNotIn("폴드 이유", {g for g, _, _ in quiz.statements(flop, "72o", "7s2d", ["Kh", "7d", "2c"], "passive", {"raise": 0, "call": 1})})

    def test_overbet_only_for_polarized_range_and_close_sizes(self):
        # HJ 오픈·BB 콜, Q♠6♦5♦에 BB 체크. 레인지 전체로는 머지드라 오버벳(150%)은 추천에서 빠지고 팟 100%가 추천.
        # 66(셋)은 그 크기로 벳하고, 레인지 평균 EV 차이가 작은 다른 크기(75% 등)는 '괜찮은 크기'
        base = {"size": 9, "start": 89, "stacks": {}, "info": {}}
        line, board, post = ["f", "f", "f", "f", "r", "f", "f", "f", "c"], ["5d", "6d", "Qs"], ["x"]
        data = quiz.range_view(quiz.query(base, line, board, post))
        overbets = [z for z in data["bet_sizes"] if "오버벳" in z["label"]]
        self.assertTrue(overbets)
        self.assertFalse(any(z["best"] for z in overbets))
        spot = quiz.hero_spot(random.Random(1), base, line, board, post, data, "6h6c")
        a = spot["answer"]
        self.assertEqual((a["best"], a["size_token"]), ("aggr", "b5.5"))
        self.assertIn("b4.1", a["size_close"])
        self.assertNotIn("b8.2", a["size_close"])  # 추천에서 뺀 오버벳은 EV가 높아도 괜찮은 크기가 아니다
        self.assertTrue(a["shape"].startswith("벳: 머지드"))  # 해설의 레인지 모양은 레인지 전체 기준

    def test_continue_a_spot_to_the_end(self):
        step = quiz.make_spot(4)  # 문제를 푼 뒤 고른 액션대로 이어 풀 수 있다
        combo, n = step["combo"], 0
        self.assertEqual(step["state"]["combo"], combo)
        self.assertFalse({combo[:2], combo[2:]} & set(step["state"]["deck"]))  # 남은 덱에 내 카드가 없다
        while not step.get("end"):
            self.assertEqual(step["combo"], combo)  # 핸드 내내 같은 내 카드
            self.assertFalse({combo[:2], combo[2:]} & set(step["board"]))
            if step["answer"]["size_token"]:
                self.assertIn(step["answer"]["size_token"], {c["token"] for c in step["choices"]} | {"r"})
            passive = next(c["token"] for c in step["choices"] if c["key"] == "passive")  # 체크·콜로 끝까지 간다
            step, n = quiz.hand_act(step["state"], passive, 1), n + 1
        self.assertGreater(n, 0)
        self.assertTrue(step["spot"])
        self.assertEqual(step["context"], quiz.make_spot(4)["context"])

    def test_fold_ends_the_hand(self):
        end = quiz.hand_act(quiz.make_spot(4)["state"], "f")
        self.assertTrue(end["end"])
        self.assertIn("폴드", end["spot"])

    def test_opponents_are_tagged_and_the_tag_changes_the_answer(self):
        base = quiz.make_base(random.Random(3))
        self.assertNotIn(base["hero"], base["reads"])  # 나는 기준(균형)
        self.assertEqual(set(base["reads"]) | {base["hero"]}, set(base["stacks"]))
        self.assertTrue(set(base["reads"].values()) <= set(quiz.TAGS))
        self.assertIn("lock=", quiz.query(base, [], [], []))
        for seed in range(3):
            spot = quiz.make_spot(seed)
            seats = {x["name"]: x for x in spot["seats"]}
            self.assertEqual(seats[spot["hero"]]["read"], "BASELINE")
            self.assertTrue(all(x["read"] in quiz.TAGS for n, x in seats.items() if n != spot["hero"]))
        # BTN 오픈을 BB가 A9o로 받는다: 레크의 오픈(좁다)에는 덜 디펜스하고, 레귤러의 오픈에는 다 디펜스한다
        rec = quiz.range_view("size=6&start=50&line=f,f,f,r,f&lock=BTN:REC")["strategy"]["A9o"]
        reg = quiz.range_view("size=6&start=50&line=f,f,f,r,f&lock=BTN:REG")["strategy"]["A9o"]
        self.assertLess(rec["call"], reg["call"])

    def test_postflop_exploits_follow_the_tag(self):
        # BTN 오픈, BB 콜, K♠7♦2♣
        line = "size=6&start=50&line=f,f,f,r,f,c&board=Ks,7d,2c"
        # BB(나)가 체크하고 BTN이 50% 벳: 닛의 벳(블러프가 적다)에는 기준 상대보다 76s를 더 접는다
        base = quiz.range_view(line + "&post=x,b2.8")["strategy"]["76s"]["call"]
        nit = quiz.range_view(line + "&post=x,b2.8&lock=BTN:NIT")
        self.assertLess(nit["strategy"]["76s"]["call"], base - 0.2)
        self.assertLess(nit["leans"]["BTN"][0], 1)
        # BB가 체크하고 BTN(나)이 벳: 스테이션에는 블러프(65s)를 줄이고 얇은 밸류(AQo)를 더 건다, 닛에는 블러프(JTs)를 늘린다
        mine = {r: quiz.range_view(line + "&post=x" + (f"&lock=BB:{r}" if r else ""))["strategy"] for r in ("", "STATION", "NIT")}
        self.assertLess(mine["STATION"]["65s"]["raise"], mine[""]["65s"]["raise"] - 0.3)
        self.assertGreater(mine["STATION"]["AQo"]["raise"], mine[""]["AQo"]["raise"] + 0.3)
        self.assertGreater(mine["NIT"]["JTs"]["raise"], mine[""]["JTs"]["raise"] + 0.3)

    def test_lean_moves_bluffs_and_thin_value(self):
        strategy = {"bluff": (0.6, 0.4), "thin": (0.5, 0.5), "nuts": (0.9, 0.1)}
        equity = {"bluff": 0.2, "thin": 0.55, "nuts": 0.9}
        self.assertEqual(quiz.NO_LEAN, (1.0, 0.0, 0.0))
        tight = postflop.lean(strategy, {"bluff"}, False, (0.5, -0.2, 1.0), equity)
        self.assertEqual(tight["bluff"], (0.3, 0.7))  # 블러프 반, 남는 몫은 체크
        self.assertEqual(tight["thin"], (0.0, 1.0))  # 밸류 기준이 높으면 얇은 밸류는 체크
        self.assertEqual(tight["nuts"], (0.9, 0.1))
        sticky = postflop.lean({"thin": (0.0, 0.5)}, set(), True, (1.0, 0.6, 0.0), equity)
        self.assertEqual(sticky["thin"], (0.0, 0.8))  # 접을 몫 0.5의 60%를 콜로

    def test_tournament_phases(self):
        import random
        rng = random.Random(0)
        self.assertEqual(round(sum(quiz.mtt_payouts(60))), 60)  # 상금 총액 = 엔트리(바이인)
        for _ in range(5):
            for paid, entries in ((2, 25), (9, 60)):
                self.assertEqual(quiz.players_left(rng, "stone", entries, paid), paid + 1)
                self.assertIn(quiz.players_left(rng, "hard", entries, paid) - paid, (2, 3))
                near = quiz.players_left(rng, "near", entries, paid) - paid
                self.assertTrue(4 <= near <= max(4, -(-paid // 5)))
                self.assertGreater(quiz.players_left(rng, "closed", entries, paid), paid + max(4, -(-paid // 5)))
                self.assertLessEqual(quiz.players_left(rng, "money", entries, paid), paid)
        base = quiz.make_base(random.Random(3))
        info = base["info"]
        others = base["field"].split(",") if base.get("field") else []
        self.assertEqual(len(base["stacks"]) + len(others), info["left"])  # 이 테이블 + 다른 테이블 = 남은 인원
        self.assertEqual(info["paid"], len(info["payouts"]))

    def test_save_writes_record(self):
        with tempfile.TemporaryDirectory() as tmp:
            name = quiz.save({"combo": "AhKh", "choice": "aggr"}, Path(tmp))
            record = json.loads((Path(tmp) / name).read_text())
            self.assertEqual(record["combo"], "AhKh")
            self.assertIn("saved", record)
