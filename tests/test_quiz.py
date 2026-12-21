import json
import tempfile
import unittest
from pathlib import Path

from simulations import quiz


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

    def test_statements_match_the_answer(self):
        for seed in range(10):
            spot = quiz.make_spot(seed)
            a = spot["answer"]
            for s in spot["statements"]:
                if s["text"].startswith("보드: "):
                    self.assertEqual(s["truth"], s["text"][4:] in a["texture"], s["text"])
                if s["text"].startswith("내 핸드: "):
                    self.assertEqual(s["truth"], s["text"][6:] == a["category"], s["text"])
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

    def test_hand_mode_plays_to_the_end(self):
        step = quiz.new_hand(1)  # SB K♦Q♥ … 플랍까지 간다
        self.assertFalse(step.get("end"))
        self.assertLess(step["answer"]["freq"].get("fold", 0), 1)  # 첫 결정은 플레이하는 핸드
        combo, streets = step["combo"], []
        while not step.get("end"):
            streets.append(step["street"])
            self.assertEqual(step["combo"], combo)  # 핸드 내내 같은 내 카드
            self.assertFalse({combo[:2], combo[2:]} & set(step["board"]))
            tokens = {c["token"] for c in step["choices"]}
            self.assertIn(step["answer"]["size_token"] or "r", tokens | {"r"})
            best = next(c["token"] for c in step["choices"] if c["key"] == step["answer"]["best"])
            step = quiz.hand_act(step["state"], best, 1)
        self.assertIn("플랍", streets)
        self.assertTrue(step["spot"])

    def test_hand_mode_fold_ends_the_hand(self):
        step = quiz.new_hand(1)
        end = quiz.hand_act(step["state"], "f")
        self.assertTrue(end["end"])
        self.assertIn("폴드", end["spot"])

    def test_save_writes_record(self):
        with tempfile.TemporaryDirectory() as tmp:
            name = quiz.save({"combo": "AhKh", "choice": "aggr"}, Path(tmp))
            record = json.loads((Path(tmp) / name).read_text())
            self.assertEqual(record["combo"], "AhKh")
            self.assertIn("saved", record)
