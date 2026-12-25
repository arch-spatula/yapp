import json
import random
import threading
import time
import unittest
import urllib.request
from urllib.parse import urlencode

from bots.ranges import combos
from bots.styles import TAG, style_range
from simulations.hand import play_hand
from simulations.range_table import range_view
from simulations.tournament import make_bots
from simulations.web import Hub, WebPlayer, serve


def answer_until_done(hub, done, replies):
    """브라우저 대신 view를 읽고 응답한다. 받은 view를 순서대로 모은다."""
    seen, last = [], 0
    while not done.is_set():
        view = hub.view
        if view["version"] != last:
            last = view["version"]
            seen.append(view)
            hub.answer(last, replies.get(view["prompt"]["kind"], "c"))
        time.sleep(0.001)
    return seen


class WebPlayerTest(unittest.TestCase):
    def test_hand_through_hub(self):
        hub = Hub()
        rng = random.Random(1)
        names = ["나"] + [f"봇{i}" for i in range(5)]
        players = [WebPlayer("나", hub, "테스트")] + list(make_bots(5, rng).values())
        done = threading.Event()
        result = {}

        def game():
            result["state"], _ = play_hand(players, (20000,) * 6, 100, 200, 0, rng, names)
            done.set()

        threading.Thread(target=game, daemon=True).start()
        views = answer_until_done(hub, done, {"next": "next"})

        action = next(v for v in views if v["prompt"]["kind"] == "action")
        self.assertEqual(len(action["seats"]), 6)
        me = next(s for s in action["seats"] if s["me"])
        self.assertEqual(len(me["cards"]), 2)
        self.assertTrue(me["actor"])
        others = [s for s in action["seats"] if not s["me"]]
        self.assertTrue(all(s["cards"] is None for s in others), "남의 카드는 쇼다운 전에 보이면 안 된다")
        self.assertEqual(views[-1]["prompt"]["kind"], "next")
        self.assertFalse(result["state"].status)

    def test_http_view_and_answer(self):
        hub = Hub()
        server = serve(hub, 0)
        port = server.server_address[1]
        hub.publish({"prompt": {"kind": "next"}})
        view = json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/view"))
        self.assertEqual(view["prompt"]["kind"], "next")
        self.assertEqual(json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/view?t=1"))["version"], view["version"])

        body = json.dumps({"version": view["version"], "text": "next"}).encode()
        urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{port}/answer", data=body))
        self.assertEqual(hub.answers.get(timeout=1), (view["version"], "next"))
        def post(path, data):
            urllib.request.urlopen(urllib.request.Request(
                f"http://127.0.0.1:{port}{path}", data=json.dumps(data, ensure_ascii=False).encode()))

        post("/label", {"name": "봇3", "label": "LAG"})
        view = json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/view"))
        self.assertEqual(view["labels"], {"봇3": "LAG"})
        self.assertEqual(view["styles"][:2], ["TAG", "LAG"])
        self.assertIn("유리대포", view["styles"])
        self.assertIn("틸터", view["major_styles"])
        self.assertNotIn("트래퍼", view["major_styles"])
        self.assertIn("트래퍼", view["styles"])
        post("/label", {"name": "봇3", "label": ""})
        view = json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/view"))
        self.assertEqual(view["labels"], {})

        page = urllib.request.urlopen(f"http://127.0.0.1:{port}/").read().decode()
        self.assertIn("<title>yapp 테이블</title>", page)
        self.assertIn('href="/ranges"', page)
        page = urllib.request.urlopen(f"http://127.0.0.1:{port}/ranges").read().decode()
        self.assertIn("<title>yapp 레인지 표</title>", page)
        data = json.load(urllib.request.urlopen(
            f"http://127.0.0.1:{port}/ranges.json?line=f,f,f,f,f,r,f,f&lock=CO:FISH:ACE_MAGNET"))
        self.assertEqual([s["label"] for s in data["seats"] if s["name"] == "CO"], ["피쉬 + 에이스 매그넷"])
        server.shutdown()
        server.server_close()


CO_OPENS = "line=f,f,f,f,f,r,f,f"  # 9인: CO가 열고 BB까지 폴드 → BB 차례
TO_BTN = "line=f,f,f,f,f,f"  # 9인: 버튼까지 폴드 → BTN 차례
BTN_3BETS = "line=f,f,f,f,f,r,r,f,f"  # CO 오픈, BTN 3벳 → CO 차례


def weight(query, part="raise"):
    """그 액션을 하는 콤보 수(빈도 포함)."""
    return sum(combos(h) * f[part] for h, f in range_view(query)["strategy"].items())


class RangeViewTest(unittest.TestCase):
    def test_short_opener_sets_the_effective_stack(self):
        # 50BB BTN이 15BB CO 오픈을 받으면 유효 스택은 15(뒤의 50BB 블라인드가 아니라 팟에 들어온 상대 기준),
        # 3벳은 CO를 올인시키는 크기(15)다. 오픈할 때는 지금처럼 남은 모든 상대 기준
        deep = range_view("size=6&start=50&line=f,f,r")
        short = range_view("size=6&start=50&line=f,f,r&stack=CO:15")
        self.assertEqual((deep["effective"], deep["raise_label"]), (50, "3벳 6"))
        self.assertEqual((short["effective"], short["raise_label"]), (15, "3벳 15"))
        self.assertEqual(range_view("size=6&start=50&line=f,f&stack=CO:15")["effective"], 15)  # CO 자신의 오픈: 내 스택이 작다
        # 차트의 레이즈가 올인이면 화면에 알린다(진한 빨강으로 칠한다)
        self.assertFalse(deep["raise_jam"])
        self.assertTrue(range_view("size=6&start=100&line=f,f,r,r,f,f,r,r")["raise_jam"])  # 5벳을 받은 CO: 6벳은 올인뿐
        self.assertEqual(range_view("size=6&start=50&line=f&stack=CO:15")["effective"], 50)  # HJ 오픈: 남은 상대 중 가장 큰 50

    def test_postflop_with_a_push_fold_stack(self):
        # 9BB BB가 HJ 오픈을 콜한 플랍: 유효 스택이 푸시폴드 구간인 자리가 있어도 계산된다(예전엔 KeyError: 'push')
        data = range_view("size=6&start=50&stack=BB:9&line=f,r,f,f,f,c&board=Kh,7d,2c")
        self.assertEqual(data["street"], "플랍")
        self.assertIsNotNone(data["actor"])

    def test_bubble_icm_with_other_tables(self):
        # 9인 20BB, BTN 올인을 BB가 받는다. 남은 19명(다른 테이블 10명) 중 18명 지급이면 콜이 크게 준다.
        # ICM 비중 0(리엔트리)이면 칩 EV와 같고, 0.3이면 그 사이다
        pay = ",".join(["4", "3", "3"] + ["2"] * 5 + ["1.5"] * 10)
        base = f"size=9&start=20&line=f,f,f,f,f,f,a,f&payouts={pay}&field=" + ",".join(["20"] * 10)
        chip = range_view("size=9&start=20&line=f,f,f,f,f,f,a,f")["call_pct"]
        full, part, none = (range_view(base + f"&icm_w={w}") for w in (1, 0.3, 0))
        self.assertEqual(full["icm"]["left"], 19)
        self.assertLess(full["call_pct"], part["call_pct"])
        self.assertLess(part["call_pct"], chip)
        self.assertEqual(none["call_pct"], chip)

    def test_postflop_icm_risk_premium(self):
        # 3명 남고 2명 지급(스톤 버블), BTN 50 · BB 48 · SB 33. 큰 스택끼리 부딪히면 잃는 칩이 훨씬 무겁다:
        # BB의 동크가 줄고, BB 팟벳을 받은 BTN의 K9o(J 것샷 + K 원오버) 콜도 준다. 리엔트리 비중 0이면 칩 EV와 같다
        line = "size=3&start=26&stack=SB:33&stack=BB:48&stack=BTN:50&line=r,f,c&board=6d,Tc,Qs"
        icm = "&payouts=1.8462,1.8462&icm_w="
        chip, bubble, none = (range_view(line + extra) for extra in ("", icm + "1", icm + "0"))
        self.assertGreater(float(bubble["notes"][0].split("×")[1].split()[0]), 2)
        self.assertLess(bubble["raise_pct"], chip["raise_pct"])
        self.assertEqual((none["raise_pct"], none["call_pct"]), (chip["raise_pct"], chip["call_pct"]))
        k9 = [range_view(line + extra + "&post=b5.5&hold=BTN:Ks9c")["strategy"]["K9o"]["call"] for extra in ("", icm + "1")]
        self.assertLess(k9[1], k9[0])

    def test_no_decision_when_everyone_else_is_allin(self):
        # 3인 스톤 버블: BTN 10BB 올인, SB 20BB 콜, BB 폴드. SB만 칩이 남았으니 플랍 체크는 결정이 아니다 → 쇼다운
        data = range_view("size=3&start=20&stack=BTN:10&stack=SB:20&stack=BB:8&line=a,c,f&board=4s,Ad,3h")
        self.assertIsNone(data["actor"])
        self.assertIn("쇼다운", data["end"])

    def test_push_range_by_position(self):
        # 9인 모두 10BB: 푸시 레인지는 고정 표가 아니라 뒤에 남은 사람·블라인드·앤티로 핸드마다 EV를 따져 정한다.
        # 뒤에 남은 사람이 적을수록 넓고(UTG < HJ < CO < BTN < SB), 순서는 올인 EV라 UTG는 J9s·T9s보다 88·A9s·KQo를 민다
        stacks = "&".join(f"stack={n}:10" for n in ["SB", "BB", "UTG", "UTG%2B1", "UTG%2B2", "LJ", "HJ", "CO", "BTN"])
        for ante in ("", "&ante=none"):
            pct = [range_view(f"size=9&{stacks}{ante}&line=" + ",".join(["f"] * i))["raise_pct"] for i in (0, 4, 5, 6, 7)]
            self.assertEqual(pct, sorted(pct), ante)
            self.assertGreater(pct[-1], 2 * pct[0])
        utg = range_view(f"size=9&{stacks}&ante=none")["strategy"]
        pushes = {h for h, f in utg.items() if f["raise"] > 0}
        self.assertTrue({"88", "A9s", "KQo"} <= pushes)
        self.assertFalse({"J9s", "T9s"} & pushes)

    def test_held_hand_keeps_its_bluff_share(self):
        # BTN 오픈·BB 콜, 플랍 체크-체크, 턴 Q♠(4♥J♣9♥). BB T♥7♥(오픈엔드 + 플러시 드로우)는 레인지 전체에선 블러프 벳.
        # 핸드 하나만 들고 계산해도 블러프 몫은 레인지 전체의 밸류 벳에서 나오므로 같은 크기에서 벳해야 한다(예전엔 0%)
        q = "size=6&start=37&stack=BTN:18&stack=BB:50&lock=BTN:UNKNOWN&line=f,f,f,r,f,c&board=4h,Jc,9h,Qs&post=x,x"
        whole = range_view(q)
        held = range_view(q + f"&hold=BB:Th7h&view={whole['view']}")
        self.assertTrue(whole["strategy"]["T7s"]["bluff"])
        self.assertTrue(held["strategy"]["T7s"]["bluff"])
        self.assertAlmostEqual(held["strategy"]["T7s"]["raise"], whole["strategy"]["T7s"]["raise"], delta=0.15)

    def test_sampled_icm_is_close_to_exact(self):
        from simulations import icm
        stacks, pay = [12, 30, 45, 8, 25, 60, 19, 33, 27], [30, 20, 12, 8]
        exact, sampled = icm.exact(stacks, pay), icm.sampled(tuple(stacks), tuple(pay))
        self.assertLess(max(abs(x - y) for x, y in zip(exact, sampled)), 0.06 * max(exact))
        self.assertAlmostEqual(sum(sampled), sum(pay), places=6)

    def test_facing_postflop_allin(self):
        # 상대가 올인해 벳·레이즈를 할 수 없는 자리(예전엔 NameError: combos)
        data = range_view("size=6&start=30&line=f,f,r,f,f,c&board=Kh,7d,2c&post=x,a")
        self.assertEqual((data["actor"], [o["token"] for o in data["options"]], data["bet_sizes"]), ("BB", ["f", "c"], []))

    def test_defaults(self):
        data = range_view("")
        self.assertEqual((data["size"], data["start"], data["ante"], data["actor"], data["spot"], data["line"]),
                         (9, 100, "bb", "UTG", "오픈", []))
        self.assertEqual([s["label"] for s in data["sizes"]], ["헤즈업"] + [f"{n}인" for n in range(3, 12)])
        self.assertEqual({s["read"] for s in data["seats"]}, {"BASELINE"})  # 읽음이 없으면 기준(균형)
        self.assertEqual([o["label"] for o in data["options"]], ["폴드", "림프 1", "오픈 2", "올인 100"])
        # 앤티 없이 모두 기준(균형)이면 기준 오픈 레인지 크기 그대로이고(9인 UTG = 11인 UTG+2),
        # 그 가장 약한 쪽 일부를 레이즈 EV가 높은 블러프로 바꾼다.
        baseline = urlencode([("lock", f"{s['name']}:BASELINE") for s in data["seats"]])
        strategy = range_view("ante=none&" + baseline)["strategy"]
        table = style_range(TAG, "open", "UTG+2")
        value = {h for h, f in strategy.items() if not f["bluff"]}
        bluff = {h for h, f in strategy.items() if f["bluff"]}
        self.assertLessEqual(value, table)
        self.assertTrue(bluff and not bluff & table)
        size = lambda hands: sum(combos(h) * strategy[h]["raise"] for h in hands)
        self.assertAlmostEqual(size(value | bluff), sum(combos(h) * strategy[h]["raise"] for h in strategy), places=6)
        self.assertLess(abs(size(value | bluff) - sum(map(combos, table))), 12)

    def test_live_table_seats(self):
        seats = range_view("")["seats"]
        self.assertEqual([(s["seat"], s["name"]) for s in seats][:3], [(1, "SB"), (2, "BB"), (3, "UTG")])  # 딜러 왼쪽부터
        self.assertEqual([s["name"] for s in seats if s["button"]], ["BTN"])
        self.assertEqual({s["name"]: s["bet"] for s in seats if s["bet"]}, {"SB": 0.5, "BB": 1})
        self.assertEqual(range_view("")["pot"], 2.5)  # 블라인드 1.5 + BB 앤티 1
        self.assertEqual([s["name"] for s in range_view("size=3")["seats"]], ["SB", "BB", "BTN"])
        self.assertEqual([s["name"] for s in range_view("size=5")["seats"]], ["SB", "BB", "HJ", "CO", "BTN"])
        self.assertEqual(range_view("size=2")["actor"], "BTN/SB")

    def test_tree_follows_any_line(self):
        # UTG+1 오픈, LJ 3벳, HJ 콜드콜, BTN 올인 → SB 차례, 다시 올릴 수 없다.
        data = range_view("line=f,r,f,r,c,f,a")
        self.assertEqual([f"{h['seat']} {h['label']}" for h in data["history"]],
                         ["UTG 폴드", "UTG+1 오픈 2", "UTG+2 폴드", "LJ 3벳 6", "HJ 콜 6", "CO 폴드", "BTN 4벳 올인 100"])
        self.assertEqual(data["actor"], "SB")
        self.assertEqual([o["token"] for o in data["options"]], ["f", "c"])
        self.assertTrue(data["spot"].endswith("올인"))
        self.assertFalse(any(f["raise"] for f in data["strategy"].values()))
        # 4벳 뒤에는 5벳이 있다(오픈 2 → 3벳 6 → 4벳 13.2 → 5벳 33: 스택의 40%보다 작아 아직 올인이 아니다).
        data = range_view("line=f,r,f,r,f,f,f,f,f,r")
        self.assertEqual((data["actor"], data["spot"]), ("LJ", "4벳을 받음"))
        self.assertEqual(data["raise_label"], "5벳 33")
        # 딥스택이면 6벳까지 레이즈로 간다.
        data = range_view("stack=UTG%2B1:500&stack=LJ:500&line=f,r,f,r,f,f,f,f,f,r,r,r")
        self.assertEqual((data["actor"], data["spot"]), ("LJ", "6벳을 받음"))
        # 콜드 3벳 이상, 스퀴즈, 림프 팟
        self.assertEqual(range_view("line=f,r,f,r")["spot"], "콜드로 3벳을 받음")
        self.assertEqual(range_view("line=f,r,f,c,c")["spot"], "스퀴즈 (콜러 2명)")
        self.assertEqual(range_view("line=f,f,f,f,f,f,c,c")["spot"], "림프 팟")
        # 끝: 모두 폴드, 콜로 닫힘. 맞지 않는 액션부터는 버린다.
        self.assertIn("BB", range_view("line=f,f,f,f,f,f,f,f")["end"])
        self.assertIn("플랍", range_view(CO_OPENS + ",c")["end"])
        self.assertEqual(range_view("line=f,x,r")["line"], ["f"])

    def test_bb_isolation_raise_over_sb_limp(self):
        # 5인: 모두 폴드하고 SB가 림프, BB가 아이솔레이션 레이즈. BB는 오픈 표가 없어 림퍼 상대 레이즈 표로 읽는다
        data = range_view("size=5&line=f,f,f,c,r3")
        self.assertEqual((data["actor"], data["spot"]), ("SB", "오픈을 받음"))
        self.assertTrue(any(f["call"] or f["raise"] for f in data["strategy"].values()))
        # 읽음을 붙인 BB(레크)의 아이솔레이션도, SB가 다시 올린 뒤의 BB 차례도 계산한다
        self.assertEqual(range_view("size=5&lock=BB:REC&line=f,f,f,c,r3")["actor"], "SB")
        self.assertEqual(range_view("size=5&line=f,f,f,c,r3,r")["actor"], "BB")

    def test_jam_after_own_raise_is_called_by_pot_odds(self):
        # 16BB: SB가 2BB로 오픈하고 BB가 올인. 팟 오즈(약 43%)로 받는다: AT·77은 콜, 96s는 폴드(예전엔 JJ+·AK만 콜했다)
        data = range_view("size=6&stack=SB:16&stack=BB:16&line=f,f,f,f,r,a")
        calls = {h for h, f in data["strategy"].items() if f["call"]}
        self.assertTrue({"ATo", "77", "AA"} <= calls)
        self.assertNotIn("96s", calls)
        self.assertTrue(any("팟 오즈" in d for d in data["details"]))

    def test_sb_limp_shove(self):
        # 16BB SB: 림프 셔브 레인지의 일부를 림프하고, BB가 아이솔레이션 레이즈하면 올인한다. BB는 그 올인을 팟 오즈로 받는다
        open_ = range_view("size=6&stack=SB:16&stack=BB:16&line=f,f,f,f")["strategy"]
        self.assertGreater(open_["AA"]["call"], 0)
        self.assertEqual(open_["T4o"]["call"] if "T4o" in open_ else 0, 0)
        data = range_view("size=6&stack=SB:16&stack=BB:16&line=f,f,f,f,c,r")
        self.assertEqual(data["spot"], "림프 셔브")
        self.assertTrue(all(data["strategy"][h]["raise"] == 1 for h in ("AA", "A5o", "22")))
        calls = {h for h, f in range_view("size=6&stack=SB:16&stack=BB:16&line=f,f,f,f,c,r,a")["strategy"].items() if f["call"]}
        self.assertTrue({"AJo", "55"} <= calls)
        self.assertNotIn("Q4o", calls)
        # 깊으면 림프 셔브가 없다
        self.assertEqual(range_view("size=6&line=f,f,f,f")["strategy"]["AA"]["call"], 0)

    def test_bluffs_only_when_raise_ev_is_positive(self):
        for line in ("", TO_BTN, CO_OPENS, BTN_3BETS, "line=f,r,f,r,f,f,f,f,f,r", "line=f,r,f,r", "start=200&line=f,r,f,r,f,f,f,f,f,r,r"):
            data = range_view(line)
            bluffs = {h for h, f in data["strategy"].items() if f["bluff"]}
            self.assertTrue(all(data["ev"][h] > 0 for h in bluffs), line)  # 손으로 고른 블러프는 없다
            # 블러프는 EV가 높은 후보부터 들어간다(레이즈하지 않은 후보보다 EV가 낮지 않다).
            if bluffs:
                raised = {h for h, f in data["strategy"].items() if f["raise"]}
                self.assertGreaterEqual(min(data["ev"][h] for h in bluffs),
                                        max((ev for h, ev in data["ev"].items() if h not in raised), default=-99))
            self.assertLessEqual(data["bluff_share"], 40, line)  # 균형: 받는 사람의 팟 오즈까지만
            # 콜 핸드는 블러프 후보가 아니다(오픈은 기준 표에서 뺀 밸류가 다시 후보로 겨룬다).
            self.assertFalse(set(data["ev"]) & {h for h, f in data["strategy"].items() if f["call"]})
        # 오픈도 레이즈 EV로 블러프를 고른다: 언노운(필드 평균) 상대로 UTG는 플레이어빌리티가 좋은 수딧 에이스(A5s 등)
        # (기준 상대로는 A5s가 기준 오픈 표 그대로 밸류다)
        unknown = "&".join(f"lock={n}:UNKNOWN" for n in ("SB", "BB", "UTG+1", "UTG+2", "LJ", "HJ", "CO", "BTN"))
        utg = {h for h, f in range_view(unknown)["strategy"].items() if f["bluff"]}
        self.assertIn("A5s", utg)
        self.assertTrue(all(h.endswith("s") for h in utg))
        # 빈도는 EV에 따라 섞는다: 맨 위는 100%, 경계 근처(작은 수딧 에이스 등)는 섞인다.
        strategy = range_view("")["strategy"]
        self.assertEqual(strategy["AA"]["raise"], 1.0)
        self.assertTrue(0 < strategy["A2s"]["raise"] < 1)
        self.assertGreaterEqual(sum(0 < f["raise"] < 0.95 for f in strategy.values()), 5)
        self.assertTrue(all(f["raise"] >= 0.05 for f in strategy.values() if f["raise"]))
        # 경계는 빈도를 섞는다.
        self.assertTrue(any(0 < f["raise"] < 1 or 0 < f["call"] < 1 for f in range_view(CO_OPENS)["strategy"].values()))

    def test_rec_reg_groups(self):
        self.assertEqual([g["label"] for g in range_view("")["groups"]], ["언노운", "레크", "레귤러", "기준(균형)"])
        self.assertEqual([s["label"] for s in range_view(CO_OPENS + "&lock=CO:REC")["seats"] if s["name"] == "CO"], ["레크"])
        # 레크는 덜 열어 좁게 받고, 레귤러는 넓게 받는다.
        self.assertLess(weight(CO_OPENS + "&lock=CO:REC", "call"), weight(CO_OPENS, "call"))
        self.assertGreater(weight(CO_OPENS + "&lock=CO:REG", "call"), weight(CO_OPENS, "call"))
        self.assertEqual(range_view(CO_OPENS + "&lock=CO:BASELINE")["strategy"], range_view(CO_OPENS)["strategy"])
        # 필드(crowd)는 읽음을 정하지 않은 모든 자리에 쓰고, 자리마다 정한 읽음이 먼저다. 모르는 값이면 기준(균형)
        data = range_view(CO_OPENS + "&crowd=REG&lock=CO:REC")
        self.assertEqual(data["crowd"], "REG")
        self.assertEqual({s["name"]: s["read"] for s in data["seats"]}, {s["name"]: "REC" if s["name"] == "CO" else "REG" for s in data["seats"]})
        self.assertEqual(range_view(CO_OPENS + "&crowd=REG")["strategy"], range_view(CO_OPENS + "&" + urlencode([("lock", f"{s['name']}:REG") for s in data["seats"]]))["strategy"])
        self.assertEqual(range_view("crowd=NOPE")["crowd"], "BASELINE")

    def test_reads_change_the_actor_response(self):
        self.assertLess(weight(CO_OPENS + "&lock=CO:NIT", "call"), weight(CO_OPENS, "call"))  # 좁게 여는 상대는 좁게 받는다
        self.assertGreater(weight(CO_OPENS + "&lock=CO:MANIAC", "call"), weight(CO_OPENS, "call"))
        # 3벳에 잘 접는 유리대포에게는 블러프 EV가 오르고, 안 접는 스테이션에게는 내려간다.
        ev = lambda q: range_view(q)["ev"]["72o"]
        self.assertGreater(ev(CO_OPENS + "&lock=CO:GLASS_CANNON"), ev(CO_OPENS))
        self.assertLess(ev(CO_OPENS + "&lock=CO:STATION"), ev(CO_OPENS))
        # 이미 폴드한 자리나 차례인 자리 자신의 읽음은 쓰지 않는다.
        self.assertEqual(range_view(CO_OPENS + "&lock=UTG:MANIAC")["strategy"], range_view(CO_OPENS)["strategy"])
        self.assertEqual(range_view(CO_OPENS + "&lock=BB:MANIAC")["strategy"], range_view(CO_OPENS)["strategy"])
        self.assertTrue(any("닛 + 에이스 매그넷" in n for n in range_view(CO_OPENS + "&lock=CO:NIT:ACE_MAGNET")["notes"]))
        # 블라인드가 약하게 막으면 더 훔치고, 넓게 3벳하는 상대에게는 넓게 받는다.
        self.assertGreater(weight(TO_BTN + "&lock=SB:NIT&lock=BB:NIT"), weight(TO_BTN))
        self.assertLess(weight(TO_BTN + "&lock=SB:STATION&lock=BB:STATION"), weight(TO_BTN))
        keep = lambda q: weight(q) + weight(q, "call")  # 4벳 + 콜
        self.assertGreater(keep(BTN_3BETS + "&lock=BTN:MANIAC"), keep(BTN_3BETS))

    def test_shove_band_splits_opens(self):
        # 시작 스택은 MTT 차트의 깊이로 나눈다. 13~20BB는 셔브 구간: 리쉬브에 콜할 AA는 미니 레이즈, 리쉬브에 접을 약한 A는
        # 오픈 셔브로 나눈다. 25BB는 숏 구간이라 나누지 않는다
        self.assertEqual(range_view("")["starts"], [10, 15, 20, 25, 30, 40, 50, 60, 80, 100, 150, 200])
        sb = range_view("size=8&start=15&line=f,f,f,f,f,f")
        self.assertEqual((sb["actor"], sb["depth_label"], sb["spot"]), ("SB", "셔브 13~20BB", "오픈 · 셔브 구간"))
        self.assertEqual(sb["strategy"]["AA"]["jam"], 0)
        self.assertGreater(sb["strategy"]["A2o"]["jam"], 0.5)
        self.assertEqual([o["token"] for o in sb["options"]], ["f", "c", "r", "a"])
        self.assertFalse(any("jam" in f for f in range_view("size=8&start=25&line=f,f,f,f,f,f")["strategy"].values()))
        # 오픈 셔브를 고르면 그 자리 레인지는 셔브한 핸드만 남는다
        rest = range_view("size=8&start=15&line=f,f,f,f,f,f,a,c")["ranges"]["SB"]
        self.assertNotIn("AA", rest)
        self.assertIn("A2o", rest)

    def test_three_bet_splits_into_jams_at_40bb(self):
        # 유효 40BB 이하에서 오픈을 받으면 3벳을 작은 3벳과 3벳 올인으로 나눈다: 4벳 올인에 콜할 AA는 작은 3벳,
        # 콜하기엔 약한 A5s는 3벳 올인. 50BB는 나누지 않는다
        sb = range_view("size=8&start=40&line=f,f,f,f,f,r")
        self.assertEqual((sb["actor"], sb["raise_label"]), ("SB", "3벳 8"))
        self.assertEqual(sb["strategy"]["AA"]["jam"], 0)
        self.assertGreater(sb["strategy"]["A5s"]["jam"], 0.5)
        self.assertFalse(any("jam" in f for f in range_view("size=8&start=50&line=f,f,f,f,f,r")["strategy"].values()))
        rest = range_view("size=8&start=40&line=f,f,f,f,f,r,a,f,c")["ranges"]["SB"]  # 3벳 올인을 고르면 올인한 핸드만 남는다
        self.assertNotIn("AA", rest)
        self.assertIn("A5s", rest)

    def test_start_and_current_stacks(self):
        self.assertEqual(range_view("start=200")["depth"], "very_deep")
        data = range_view("start=200&stack=CO:30&" + CO_OPENS)
        self.assertEqual((data["effective"], data["depth"]), (30, "short"))  # 내 200BB가 아니라 상대 30BB로 잰다
        self.assertEqual(range_view("stack=BB:60&" + CO_OPENS)["depth"], "mid")  # 내가 더 짧으면 내 스택
        # 10BB면 오픈이 곧 올인이고, 올인을 받으면 콜만 한다.
        self.assertEqual([o["token"] for o in range_view("stack=CO:10&line=f,f,f,f,f")["options"]], ["f", "c", "a"])
        push = range_view("stack=CO:10&line=f,f,f,f,f,a,f,f")
        self.assertEqual(push["depth"], "push")
        self.assertTrue(push["call_pct"] and not push["raise_pct"])

    def test_raise_sizing_methods(self):
        labels = lambda q: [o["label"] for o in range_view(q)["options"]]
        self.assertEqual(range_view("")["sizing"], "auto")
        self.assertIn("오픈 2", labels(""))
        # 라이브: 얼리 4.5배, 레이트(CO·BTN) 3.5배. 3벳도 같은 배수(블라인드는 얼리).
        self.assertIn("오픈 4.5", labels("sizing=live"))  # 9인 UTG
        self.assertIn("오픈 3.5", labels("sizing=live&line=f,f,f,f,f"))  # CO
        self.assertIn("3벳 15.8", labels("sizing=live&line=f,f,f,f,f,r,f,f"))  # BB가 CO 3.5 오픈에 4.5배
        # MSS: 지금 팟(블라인드 1.5 + BB 앤티 1) + 3BB, 얼리 +1, 미들 +0.5, 레이트 0
        self.assertIn("오픈 6.5", labels("sizing=mss"))  # UTG(얼리)
        self.assertIn("오픈 6", labels("sizing=mss&line=f,f,f"))  # LJ(미들)
        self.assertIn("오픈 5.5", labels("sizing=mss&line=f,f,f,f,f"))  # CO
        # 커스텀: 오픈 3BB, 3벳 3배, 4벳 이후 2배
        q = "sizing=custom&c_open=3&c_three=3&c_four=2"
        self.assertIn("오픈 3", labels(q))
        self.assertIn("3벳 9", labels(q + "&line=f,f,f,f,f,r,f,f"))
        self.assertIn("4벳 18", labels(q + "&line=f,f,f,f,f,r,f,f,r"))
        self.assertEqual(range_view("sizing=custom&c_open=abc")["custom"]["open"], 2.0)  # 숫자가 아니면 기본값
        self.assertEqual(range_view("sizing=nope")["sizing"], "auto")

    def test_held_hands_replace_ranges(self):
        q = "line=f,f,f,f,f,r,f,f,c&board=Ah,7c,2d"
        data = range_view(q + "&hold=CO:KK")
        self.assertEqual(data["holds"], {"CO": ["KK"]})
        self.assertEqual(data["ranges"]["CO"], {"KK": 1.0})  # 들고 있다고 정하면 그 핸드만
        self.assertGreater(len(data["ranges"]["BB"]), 1)  # 정하지 않은 자리는 모른다고 보고 레인지
        self.assertEqual(data["analysis"]["players"]["CO"]["categories"]["pair"], 100)  # KK는 A 아래 페어
        # 여러 개(기억나지 않을 때)도 되고, 모르는 핸드 이름은 버린다.
        self.assertEqual(range_view(q + "&hold=BB:A5s,A4s,XX")["holds"], {"BB": ["A5s", "A4s"]})

    def test_custom_preflop_raise(self):
        # UTG 림프 뒤 UTG+1이 2BB로 민레이즈(기본 아이솔레이션은 오픈 + 림퍼당 1BB)
        data = range_view("line=c,r2")
        self.assertEqual([h["label"] for h in data["history"]], ["림프 1", "레이즈 2"])
        self.assertEqual(data["line"], ["c", "r2"])
        self.assertEqual(range_view("line=c,r1.5")["line"], ["c"])  # 최소 레이즈(2)보다 작으면 버린다
        self.assertEqual(range_view("line=r7")["history"][0]["label"], "오픈 7")
        self.assertEqual(range_view("line=r7,r12")["line"], ["r7"])  # 3벳 12는 최소 레이즈(13) 미만이라 버린다
        self.assertEqual(range_view("line=r7,r13")["history"][1]["label"], "3벳 13")

    def test_store_games(self):
        data = range_view("brand=headsup&game=daily_satellite&level=6")  # 600/1200, BB 앤티 1200
        self.assertEqual((data["game"], data["level"], data["ante"]), ("daily_satellite", 6, "bb"))
        self.assertEqual(data["start"], 25.0)  # 30000칩 ÷ 1200
        self.assertEqual(data["early"], 4.2)  # 얼리칩 5000 ÷ 1200
        data = range_view("brand=headsup&game=daily&level=10")  # 7000/14000, 앤티 없음
        self.assertEqual((data["start"], data["early"], data["ante"]), (1.4, 0.0, "none"))
        self.assertEqual(range_view("brand=headsup&game=daily&level=99")["level"], 1)  # 없는 레벨은 1
        self.assertEqual(range_view("brand=headsup&game=nope")["game"], "")
        self.assertEqual(range_view("game=daily")["game"], "")  # 브랜드를 고르지 않으면 게임도 없다
        listed = range_view("")["brands"]
        self.assertEqual([b["label"] for b in listed if b.get("planned")],
                         [f"{n} (예정)" for n in ["미믹", "야자수", "러너펍", "잭펍", "치즈펍"]])
        brands = {b["name"]: b for b in listed if not b.get("planned")}
        self.assertEqual(brands["headsup"]["label"], "헤즈업")
        games = {g["name"]: g for g in brands["headsup"]["games"]}
        self.assertEqual(len(games["daily"]["levels"]), 16)
        self.assertEqual(len(games["highroller_satellite"]["levels"]), 23)
        self.assertEqual(games["highroller_satellite"]["won"], 50000)
        self.assertEqual(list(games), ["daily", "double_daily", "daily_satellite", "highroller_satellite"])
        self.assertEqual({k: g["early"] for k, g in games.items()},
                         {"daily": 0, "double_daily": 5000, "daily_satellite": 5000, "highroller_satellite": 5000})
        self.assertTrue(all(g["start_players"] == 4 for g in games.values()))
        sat = games["daily_satellite"]["levels"]
        self.assertTrue(all(l["ante"] == (l["bb"] if l["level"] >= 3 else 0) for l in sat))  # 레벨 3부터 BB 앤티

    def test_range_shapes(self):
        from simulations.range_table import range_shape
        strength = {h: -i for i, h in enumerate("ABCDEFGHIJ")}  # A가 가장 강하다
        active = dict.fromkeys("ABCDEFGHIJ", 1.0)
        self.assertEqual(range_shape(dict.fromkeys("ABC", 1.0), active, strength), "리니어")
        self.assertEqual(range_shape(dict.fromkeys("ABIJ", 1.0), active, strength), "폴러라이즈드")
        self.assertEqual(range_shape(dict.fromkeys("ABDEF", 1.0), active, strength), "머지드")
        self.assertEqual(range_shape(dict.fromkeys("DEFG", 1.0), active, strength), "컨덴스드(캡드)")
        self.assertEqual(range_shape(dict.fromkeys("HIJ", 1.0), active, strength), "약한 쪽(캡드)")
        self.assertEqual(range_shape({}, active, strength), "")
        # BTN이 CO 오픈을 받으면: 3벳은 밸류 + A4s 같은 블러프(중간은 콜), 콜은 넛츠가 빠진 중간
        shape = range_view("line=f,f,f,f,f,r")["shape"]
        self.assertRegex(shape, r"^3벳: 폴러라이즈드 \(블러프 \d+%\) · 콜: 컨덴스드\(캡드\)$")

    def test_icm(self):
        from simulations.icm import icm
        self.assertEqual(icm([10, 10, 10], [1, 1]), [2 / 3] * 3)
        self.assertEqual(icm([30, 0], [5]), [5.0, 0.0])
        self.assertAlmostEqual(sum(icm([50, 30, 20], [2, 6])), 8)
        q = "brand=headsup&game=daily_satellite&level=11&size=6"
        self.assertEqual(range_view(q + "&entries=14")["icm"]["payouts"], [1, 1])  # 14엔트리부터 티켓 2장
        self.assertEqual(range_view(q)["icm"]["entries"], 6)  # 기본은 테이블 인원(4명 미만이면 시작 인원)
        bubble = range_view(q + "&entries=14&line=f,f,a")  # 티켓 2장, 6명 남은 버블에서 올인을 받음
        flat = range_view(q + "&entries=6&line=f,f,a")  # 티켓 1장이면 ICM = 칩 EV
        self.assertLess(bubble["call_pct"], flat["call_pct"])
        self.assertIn("ICM 콜 ×1.00", flat["notes"])
        self.assertLess(range_view(q + "&entries=14")["raise_pct"], range_view(q + "&entries=6")["raise_pct"])
        self.assertIsNone(range_view("size=6")["icm"])  # 매장 게임을 고르지 않으면 ICM 없음
        daily = range_view("brand=headsup&game=double_daily&entries=20")["icm"]["payouts"]
        self.assertEqual(daily, [3.6923, 3.6923])  # 데일리(1.8462매)의 2배를 1·2등이 하나씩

    def test_small_blind(self):
        self.assertEqual(range_view("ante=none")["sb"], 0.5)  # 기본은 BB의 절반
        data = range_view("ante=none&sb=1")  # 10/10처럼 SB가 BB와 같다
        self.assertEqual((data["sb"], data["pot"]), (1.0, 2.0))
        self.assertEqual(next(s["bet"] for s in data["seats"] if s["name"] == "SB"), 1.0)
        self.assertEqual(range_view("ante=none&sb=1&size=2")["pot"], 2.0)  # 헤즈업도 버튼·SB가 1BB
        self.assertEqual(range_view("sb=5")["sb"], 1.0)  # BB보다 클 수 없다
        # 죽은 칩이 많을수록 오픈이 넓어진다
        self.assertGreater(range_view("ante=none&sb=1")["raise_pct"], range_view("ante=none")["raise_pct"])

    def test_final_nine(self):
        data = range_view("brand=finalnine&game=double_daily&level=1")  # 10/10, 500칩
        self.assertEqual((data["start"], data["sb"], data["ante"], data["icm"]), (50.0, 1.0, "none", None))  # 등수 상금이 없어 칩 EV
        self.assertEqual(range_view("brand=finalnine&game=double_daily&level=2")["start"], 10.0)  # 50/50
        # 캐시게임처럼 자동 오픈이 3BB다(다른 방법은 그대로)
        self.assertEqual(data["auto_open"], 3.0)
        self.assertIn("오픈 3", [o["label"] for o in data["options"]])
        self.assertIn("오픈 2.5", [o["label"] for o in range_view("brand=finalnine&game=double_daily&sizing=custom&c_open=2.5")["options"]])
        self.assertEqual(range_view("")["auto_open"], 2.0)
        brands = {b["name"]: b for b in range_view("")["brands"]}
        game = brands["finalnine"]["games"][0]
        self.assertEqual([(g["label"], g.get("planned")) for g in brands["finalnine"]["games"][1:]],
                         [(f"{n} (예정)", True) for n in ["몬스터", "바운티", "프리즈아웃"]])  # 아직 구조를 넣지 않은 게임
        self.assertEqual(range_view("brand=finalnine&game=몬스터")["game"], "")  # 예정 게임은 고를 수 없다
        self.assertEqual((brands["finalnine"]["label"], game["won"], [l["minutes"] for l in game["levels"]]), ("파이널 나인", 10000, [40, 10]))

    def test_antes(self):
        self.assertGreater(weight(TO_BTN + "&ante=bb"), weight(TO_BTN + "&ante=none"))
        self.assertGreater(weight(CO_OPENS + "&ante=all", "call"), weight(CO_OPENS + "&ante=none", "call"))
        self.assertEqual(range_view("ante=all")["pot"], 1.5 + 9 * 0.125)
        self.assertTrue(any("앤티" in n for n in range_view(TO_BTN)["details"]))  # 기본이 BB 앤티
        self.assertFalse(any("앤티" in n for n in range_view(TO_BTN)["notes"]))  # 화면 글에는 설정을 다시 쓰지 않는다
        # 3벳 팟에는 앤티를 반영하지 않는다.
        self.assertEqual(range_view(BTN_3BETS + "&ante=bb")["strategy"], range_view(BTN_3BETS + "&ante=none")["strategy"])

    def test_early_chips_per_seat(self):
        data = range_view("start=100&early=20&late=UTG")  # 얼리칩 20BB
        stacks = {s["name"]: (s["stack"], s["early"]) for s in data["seats"]}
        self.assertEqual(stacks["BB"], (120, True))
        self.assertEqual(stacks["UTG"], (100, False))  # 늦게 들어와 얼리칩을 못 받았다
        self.assertEqual(range_view("early=20&stack=BB:50")["seats"][1]["stack"], 50)  # 직접 정한 현재 스택이 우선
        self.assertEqual(range_view("start=30&early=50&late=CO&" + CO_OPENS)["effective"], 30)
        self.assertEqual(range_view("start=100&early=16.7")["seats"][0]["stack"], 116.7)  # 소수도 받는다
        self.assertEqual(range_view("early=-5")["early"], 0)

    def test_buy_in_policy_is_shown_only(self):
        self.assertEqual((range_view("")["buyin"], range_view("")["times_choices"]), ("freezeout", []))
        data = range_view("buyin=rebuy&times=0")
        self.assertEqual((data["buyin"], data["times"]), ("rebuy", 0))
        self.assertEqual([c["label"] for c in data["times_choices"]], ["1회", "2회", "3회", "무제한"])
        self.assertEqual([b["label"] for b in data["buyins"]], ["프리즈아웃", "리엔트리", "리바이"])
        self.assertEqual(range_view("buyin=rebuy&times=9")["times"], 1)  # 고를 수 없는 횟수는 첫 값
        # 리엔트리는 총 참여 횟수를 숫자로 받는다. 기본 2, 0은 무제한.
        self.assertEqual([range_view(f"buyin=reentry&times={t}")["times"] for t in ("9", "", "x", "0", "-3")], [9, 2, 2, 0, 0])
        self.assertEqual(range_view(TO_BTN + "&buyin=rebuy")["strategy"], range_view(TO_BTN)["strategy"])  # 레인지는 그대로

    def test_unknown_values_fall_back(self):
        data = range_view("size=99&start=7&ante=x&early=abc&line=zz&stack=CO:abc&lock=CO:NOPE")
        self.assertEqual((data["size"], data["start"], data["ante"], data["early"], data["actor"], data["line"]),
                         (9, 100, "bb", 0, "UTG", []))
        self.assertEqual({s["read"] for s in data["seats"]}, {"BASELINE"})


if __name__ == "__main__":
    unittest.main()
