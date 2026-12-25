import random
import unittest
import warnings

from pokerkit import Card, NoLimitTexasHoldem

from bots.ranges import GRID, HANDS, RANGES, combos, hand_class, parse, percent, scale
from bots.styles import (BASE_STYLES, FISH, GLASS_CANNON, PUSH, SHORT_STACKER, STATION, TAG, TRAITS, RANGE_SCALES,
                         StyleBot, combine, preflop_spot, stack_depth, style_range, vs_open_key)
from simulations.hand import AUTOMATIONS, chip_divmod

warnings.filterwarnings("ignore", "A card being dealt")


class NotationTest(unittest.TestCase):
    def test_grid(self):
        self.assertEqual(len(HANDS), 169)
        self.assertEqual(GRID[0][:3], ["AA", "AKs", "AQs"])  # 오른쪽 위가 수딧
        self.assertEqual([row[0] for row in GRID[:3]], ["AA", "AKo", "AQo"])  # 왼쪽 아래가 오프수딧
        self.assertEqual(GRID[12][12], "22")
        self.assertEqual(sum(map(combos, HANDS)), 1326)

    def test_parse(self):
        cases = {
            "22+": 13, "TT+": 5, "A2s+": 12, "KTo+": 3, "A5s-A2s": 4, "QQ-88": 5, "AK": 2, "AKs, AKo, AK": 2,
            "T9s": 1, "": 0,
        }
        for text, count in cases.items():
            self.assertEqual(len(parse(text)), count, text)
        self.assertEqual(parse("KTo+"), {"KTo", "KJo", "KQo"})
        self.assertEqual(parse("A5s-A3s"), {"A5s", "A4s", "A3s"})
        for bad in ("AKx", "A2s-A5s", "88-QQ", "A5s-K2s", "A5s-A2o"):
            with self.assertRaises(ValueError, msg=bad):
                parse(bad)

    def test_hand_class(self):
        self.assertEqual(hand_class(Card.parse("AhKh")), "AKs")
        self.assertEqual(hand_class(Card.parse("KdAh")), "AKo")
        self.assertEqual(hand_class(Card.parse("7c7d")), "77")

    def test_scale(self):
        base = parse("TT+, AQs+, AKo")  # 30 + 8 + 12 = 50콤보
        wide, narrow = scale(base, 2), scale(base, 0.5)
        self.assertTrue(base < wide and narrow < base)
        # 목표 콤보 수에 가장 가깝게 멈춘다(핸드 하나는 최대 12콤보).
        self.assertLessEqual(abs(sum(map(combos, wide)) - 100), 6)
        self.assertLessEqual(abs(sum(map(combos, narrow)) - 25), 6)
        self.assertEqual(scale(parse("AA, KK"), 0.4), {"AA"})  # 작은 레인지가 통째로 사라지지 않는다
        self.assertIn("AA", narrow)  # 약한 핸드부터 뺀다
        self.assertEqual(percent(scale(base, 100)), 100)


class RangeDataTest(unittest.TestCase):
    def test_every_range_parses_for_every_style(self):
        every = list(BASE_STYLES) + [combine(base, t) for t in TRAITS for base in t.fits]
        for style in every:
            for key in RANGE_SCALES:
                table_name = key.split(".")[0]
                subs = {"open": list(RANGES["open"]), "squeeze": list(RANGES["squeeze"]),
                        "vs_3bet": ["IP", "OOP"] + [f"{o}.{side}" for o in RANGES["open"] for side in ("IP", "OOP")], "tree": list(RANGES["tree"]), "reshove": list(RANGES["reshove"]),
                        "vs_open": [f"{o}.{m}" for o, t in RANGES["vs_open"].items() for m in t]}.get(table_name, [""])
                for sub in subs:
                    style_range(style, key, sub)

    def test_open_ranges_widen_toward_button(self):
        order = ["UTG", "UTG+1", "UTG+2", "UTG+3", "UTG+4", "LJ", "HJ", "CO", "BTN"]
        for tight, loose in zip(order, order[1:]):
            self.assertLessEqual(parse(RANGES["open"][tight]), parse(RANGES["open"][loose]), (tight, loose))

    def test_four_bet_is_inside_three_bet_response(self):
        for side in ("IP", "OOP"):
            self.assertLessEqual(parse(RANGES["vs_4bet"]["raise"]), parse(RANGES["vs_3bet"][side]["raise"]), side)

    def test_later_opens_are_defended_wider(self):
        # 같은 자리라도 뒷자리 오픈일수록 3벳·콜이 넓다.
        vs = RANGES["vs_open"]
        for me, openers in (("BB", ["EP", "MP", "CO", "BTN", "SB"]), ("SB", ["EP", "MP", "CO", "BTN"]),
                            ("IP", ["EP", "MP", "CO"])):
            for tight, loose in zip(openers, openers[1:]):
                for action in ("raise", "call"):
                    tight_r, loose_r = (parse(vs[o][me]["raise"]) | parse(vs[o][me][action]) for o in (tight, loose))
                    self.assertLessEqual(percent(tight_r), percent(loose_r), (me, tight, loose, action))
        squeeze = [percent(parse(RANGES["squeeze"][g]["raise"])) for g in ("EP", "MP", "LATE")]
        self.assertEqual(squeeze, sorted(squeeze))
        self.assertLess(percent(parse(RANGES["vs_3bet"]["OOP"]["call"])), percent(parse(RANGES["vs_3bet"]["IP"]["call"])))
        # 오프너는 3벳을 받으면 자리와 상관없이 자기 오픈 레인지의 절반 남짓을 계속 간다(아무 두 장 3벳이 이득이 되지 않게)
        for seat in ("UTG", "HJ", "BTN", "SB"):
            opened = parse(RANGES["open"][seat])
            for side, share in (("IP", 0.6), ("OOP", 0.5)):
                table = RANGES["vs_3bet"][seat][side]
                kept = opened & (parse(table["raise"]) | parse(table["call"]))
                self.assertAlmostEqual(percent(kept) / percent(opened), share, delta=0.1, msg=(seat, side))  # 좁은 UTG는 핸드 단위라 조금 어긋난다

    def test_vs_open_key(self):
        self.assertEqual(vs_open_key("UTG", "BB"), "EP.BB")
        self.assertEqual(vs_open_key("HJ", "BTN"), "MP.IP")
        self.assertEqual(vs_open_key("BTN", "SB"), "BTN.SB")
        self.assertEqual(vs_open_key("BTN/SB", "BB"), "SB.BB")  # 헤즈업
        self.assertEqual(vs_open_key("SB", "CO"), "SB.BB")  # SB 앞의 림퍼는 가까운 표로 대신한다
        self.assertEqual(vs_open_key("UTG+1", "BTN"), "EP.LATE")  # 앞 포지션 오픈에 CO·BTN은 따로
        self.assertEqual(vs_open_key("UTG+1", "HJ"), "EP.IP")

    def test_early_three_bet_wider_than_four_bet(self):
        # 앞 포지션 오픈에 대한 3벳 밸류는 4벳 밸류(QQ+·AK)보다 넓고, CO·BTN은 HJ보다 넓다
        four = parse(RANGES["vs_3bet"]["IP"]["raise"])
        ip, late = (parse(RANGES["vs_open"]["EP"][k]["raise"]) for k in ("IP", "LATE"))
        self.assertTrue(four < ip < late)

    def test_button_bluff_three_bets_early_open(self):
        # 레인지 표: UTG+1 오픈에 BTN은 블러프 3벳을 섞고(EV가 0보다 조금 작아도 균형 비율까지), HJ보다 넓게 3벳한다
        from simulations.range_table import range_view
        btn, hj = (range_view(f"size=9&start=100&ante=bb&line={line}") for line in ("f,r,f,f,f,f", "f,r,f,f"))
        self.assertTrue(any(f["bluff"] for f in btn["strategy"].values()))
        self.assertGreater(btn["raise_pct"], hj["raise_pct"])

    def test_bluff_three_bets_are_weak_aces_not_hands_that_call(self):
        # LJ 오픈에 BTN(기본 읽음 = 기준): 블러프 3벳은 콜로는 약한 A5s 같은 핸드이고, 콜이 나은 KJs·ATs는 블러프가 아니다
        from simulations.range_table import range_view
        bluffs = {h for h, f in range_view("size=9&start=100&ante=bb&line=f,f,f,r,f,f")["strategy"].items() if f["bluff"]}
        self.assertIn("A5s", bluffs)
        self.assertFalse(bluffs & {"KJs", "ATs", "KQo"})

    def test_styles_scale_ranges(self):
        self.assertGreater(percent(style_range(STATION, "vs_open.call", "CO.BB")),
                           percent(style_range(TAG, "vs_open.call", "CO.BB")))
        self.assertEqual(style_range(TAG, "limp.call"), frozenset())  # TAG는 림프하지 않는다
        self.assertTrue(style_range(FISH, "limp.call"))


class StackDepthTest(unittest.TestCase):
    def test_depth_by_effective_stack(self):
        for bb, depth in ((800, "very_deep"), (500, "very_deep"), (200, "very_deep"), (150, "deep"), (100, "deep"), (60, "mid"), (40, "mid"), (25, "short"), (13, "short"), (12, PUSH)):
            self.assertEqual(stack_depth(TAG, bb), depth, bb)
        self.assertEqual(stack_depth(combine(TAG, SHORT_STACKER), 20), PUSH)  # 숏스태커는 25BB부터 푸시폴드

    def test_depth_scales_ranges(self):
        def call(depth):
            return style_range(TAG, "vs_open.call", "CO.BB", depth=depth)
        self.assertTrue(call("very_deep") > call("deep") > call("mid") > call("short"))  # 깊을수록 콜이 넓다
        self.assertGreater(style_range(TAG, "vs_open.raise", "CO.IP", depth="short"),
                           style_range(TAG, "vs_open.raise", "CO.IP", depth="mid"))  # 얕으면 3벳이 넓다
        self.assertEqual(style_range(TAG, "short.push", depth="deep"), style_range(TAG, "short.push"))


def preflop(holes, actions=(), stacks=None):
    """holes 순서대로 카드를 돌리고 actions('r 600', 'c', 'f')를 진행한 상태."""
    game = NoLimitTexasHoldem(AUTOMATIONS, False, 0, (100, 200), 200, divmod=chip_divmod)
    state = game(stacks or [20000] * len(holes), len(holes))
    for hole in holes:
        state.deal_hole(hole)
    for action in actions:
        if action == "f":
            state.fold()
        elif action == "c":
            state.check_or_call()
        else:
            state.complete_bet_or_raise_to(int(action.split()[1]))
    return state


FOLD, CALL, RAISE = "Folding", "CheckingOrCalling", "CompletionBettingOrRaisingTo"


def last_action(state):
    """마지막 플레이어 행동. 콜로 스트리트가 끝나면 뒤에 카드 태우기 같은 자동 동작이 붙는다."""
    return next(type(op).__name__ for op in reversed(state.operations) if type(op).__name__ in (FOLD, CALL, RAISE))
JUNK = ["2c3d", "4h7s", "2h8d", "3s9c", "4c8h", "2s7d", "3h8c", "4d9s"]  # 9인 테이블을 채우는 약한 패


class PreflopSpotTest(unittest.TestCase):
    def test_spot(self):
        # 9인: 0=SB, 1=BB, 2=UTG ... 8=BTN
        state = preflop(JUNK + ["5c6c"], ["c", "c", "r 600", "c"])  # UTG·UTG+1 림프, UTG+2 레이즈, LJ 콜
        self.assertEqual(preflop_spot(state), (1, 2, 1))

    def act(self, style, holes, actions=(), stacks=None):
        state = preflop(holes, actions, stacks)
        StyleBot(style, random.Random(0)).act(state)
        return last_action(state), state

    def test_tag_open_by_position(self):
        # UTG(2번)는 66은 열고 55는 접는다. 버튼(8번)은 55를 연다.
        self.assertEqual(self.act(TAG, JUNK[:2] + ["6s6d"] + JUNK[2:])[0], RAISE)
        self.assertEqual(self.act(TAG, JUNK[:2] + ["5s5d"] + JUNK[2:])[0], FOLD)
        self.assertEqual(self.act(TAG, JUNK + ["5s5d"], ["f"] * 6)[0], RAISE)

    def test_utg_tightens_with_more_players(self):
        # 66은 9인 UTG에서는 열지만, 뒤에 두 명이 더 있는 11인 UTG에서는 접는다.
        self.assertEqual(self.act(TAG, JUNK[:2] + ["6s6d"] + JUNK[2:])[0], RAISE)
        eleven = JUNK[:2] + ["6s6d"] + JUNK[2:] + ["Kc5h", "Qd6c"]
        self.assertEqual(self.act(TAG, eleven)[0], FOLD)
        self.assertEqual(self.act(TAG, ["Kc5h", "Qd6c", "7s7d"] + JUNK)[0], RAISE)  # 77은 11인 UTG에서도 연다

    def test_tag_versus_open(self):
        # UTG 오픈 600을 받은 BB(1번, 마지막): QQ는 3벳, 76s는 콜, 72o는 폴드
        for hole, expected in (("QsQd", RAISE), ("7h6h", CALL), ("7d2s", FOLD)):
            state = preflop(["8c3h", hole, "5c5d", "Ks4c", "Qh3s", "Jd2c", "Tc4d", "9h2d", "8s4h"],
                            ["r 600"] + ["f"] * 7)
            StyleBot(TAG, random.Random(0)).act(state)
            self.assertEqual(last_action(state), expected, hole)

    def test_defends_wider_against_late_open(self):
        # BB(1번) TAG가 A9o를 들었다. UTG 오픈에는 접고 버튼 오픈에는 콜한다.
        holes = ["8c3h", "Ad9c", "5c5d", "Ks4c", "Qh3s", "Jd2c", "Tc4d", "9h2d", "8s4h"]
        self.assertEqual(self.act(TAG, holes, ["r 600"] + ["f"] * 7)[0], FOLD)
        self.assertEqual(self.act(TAG, holes, ["f"] * 6 + ["r 600", "f"])[0], CALL)

    def test_three_bets_wider_against_late_open(self):
        # SB(0번) TAG가 99를 들었다. 콜러가 없으면 SB는 3벳 아니면 폴드라 UTG 오픈에도 플랫하지 않고, 버튼 오픈에는 3벳한다.
        holes = ["9s9d", "8c3h", "5c5d", "Ks4c", "Qh3s", "Jd2c", "Tc4d", "9h2d", "8s4h"]
        self.assertIn(self.act(TAG, holes, ["r 600"] + ["f"] * 6)[0], (FOLD, RAISE))
        self.assertEqual(self.act(TAG, holes, ["f"] * 6 + ["r 600"])[0], RAISE)

    def test_small_blind_three_bets_or_folds(self):
        # 버튼 오픈을 콜러 없이 받은 SB: 숙련된 성향(TAG)은 어떤 핸드로도 플랫하지 않는다. 피쉬는 플랫한다
        from bots.ranges import HANDS
        def moves(style):
            out = set()
            for hand in HANDS:
                r1, r2 = hand[0], hand[1]
                cards = r1 + "s" + r2 + ("s" if hand.endswith("s") else "h" if r1 != r2 else "d")
                holes = [cards, "8c3h", "5c5d", "Ks4c", "Qh3s", "Jd2c", "Tc4d", "9h2d", "7d4h"]
                out.add(self.act(style, holes, ["f"] * 6 + ["r 600"])[0])
            return out
        self.assertEqual(moves(TAG), {FOLD, RAISE})
        self.assertIn(CALL, moves(FISH))

    def test_calls_three_bet_tighter_out_of_position(self):
        # CO(4번)가 KJo로 오픈했다가 3벳을 받았다. 뒤(BB)의 3벳이면 포지션이 있어 콜하고, 버튼의 3벳이면 포지션이 없어 접는다.
        holes = ["8c3h", "7d2s", "9s4c", "Qh3s", "KsJd", "Td2c"]
        ip = preflop(holes, ["f", "f", "r 600", "f", "f", "r 1800"])
        StyleBot(TAG, random.Random(0)).act(ip)
        self.assertEqual(last_action(ip), CALL)
        oop = preflop(holes, ["f", "f", "r 600", "r 1800", "f", "f"])
        StyleBot(TAG, random.Random(0)).act(oop)
        self.assertEqual(last_action(oop), FOLD)

    def test_late_opener_continues_wider_against_three_bet(self):
        # 버튼(2번)이 55로 오픈하고 BB(1번)가 3벳: 넓은 버튼 오픈이라 콜한다(앞자리 표였으면 66까지만 콜)
        state = preflop(["8c3h", "7d2s", "5s5d"], ["r 600", "f", "r 1800"])
        StyleBot(TAG, random.Random(0)).act(state)
        self.assertEqual(last_action(state), CALL)

    def test_squeeze_narrows_with_more_callers(self):
        # CO 오픈을 받은 BB(1번) TAG의 A4s(50BB, 미들 구간). 버튼 한 명만 콜했으면 스퀴즈하고,
        # 버튼과 SB가 둘 다 콜했으면 스퀴즈 레인지에서 빠져 콜만 한다.
        holes = [JUNK[0], "As4s"] + JUNK[1:]
        stacks = [10000] * 9
        self.assertEqual(self.act(TAG, holes, ["f"] * 5 + ["r 600", "c", "f"], stacks)[0], RAISE)
        self.assertEqual(self.act(TAG, holes, ["f"] * 5 + ["r 600", "c", "c"], stacks)[0], CALL)

    def test_glass_cannon_folds_to_three_bet(self):
        # 버튼(2번)이 오픈한 뒤 3벳을 받으면 TAG는 KTs를 콜하고 유리대포는 접는다.
        for style, expected in ((TAG, CALL), (GLASS_CANNON, FOLD)):
            state = preflop(["8c3h", "QsQd", "KhTh"], ["r 600", "f", "r 1800"])
            StyleBot(style, random.Random(0)).act(state)
            self.assertEqual(last_action(state), expected, style.name)

    def test_fish_limps_tag_folds(self):
        hole = JUNK[:2] + ["Th8h"] + JUNK[2:]  # UTG T8s
        self.assertEqual(self.act(FISH, hole)[0], CALL)
        self.assertEqual(self.act(TAG, hole)[0], FOLD)

    def test_short_all_in_is_not_a_three_bet(self):
        # 버튼 TAG가 600으로 오픈하고 BB가 700으로 짧게 올인했다. 3벳이 아니라 오픈 대응으로 보고 AJo를 콜한다.
        state = preflop(["8c3h", "QsQd", "AhJd"], ["r 600", "f", "r 700"], stacks=[20000, 700, 20000])
        self.assertEqual(preflop_spot(state), (1, 0, 0))
        StyleBot(TAG, random.Random(0)).act(state)
        self.assertEqual(last_action(state), CALL)

    def test_big_stack_uses_effective_stack(self):
        # 버튼(8번) TAG 100BB가 UTG의 10BB 올인을 받으면 T9s를 접는다(푸시폴드 콜 레인지).
        # 같은 패로 깊은 스택의 600 오픈을 받으면 콜한다.
        holes = ["8c3h", "7d2s", "4h4d"] + JUNK[3:] + ["Th9h"]
        stacks = [20000] * 9
        self.assertEqual(self.act(TAG, holes, ["r 600"] + ["f"] * 5, stacks)[0], CALL)
        self.assertEqual(self.act(TAG, holes, ["r 2000"] + ["f"] * 5, [20000, 20000, 2000] + [20000] * 6)[0], FOLD)

    def test_short_all_in_under_raise_keeps_deep_depth(self):
        # UTG(2번)가 1.5BB로 짧게 올인했다(풀 레이즈 아님). UTG+1 TAG 100BB는 AQs로 평소처럼 오픈하고 전 스택을 밀지 않는다.
        holes = ["8c3h", "7d2s", "4h4d", "AsQs"] + JUNK[3:]
        action, state = self.act(TAG, holes, ["r 300"], [20000, 20000, 300] + [20000] * 6)
        self.assertEqual(action, RAISE)
        self.assertEqual(state.bets[3], 500)  # 2.5BB 오픈

    def test_deep_bot_calls_short_shove(self):
        # UTG가 10BB 올인했다. UTG+1 TAG 100BB는 77로 콜만 하고 다시 올인하지 않는다.
        holes = ["8c3h", "7d2s", "4h4d", "7h7c"] + JUNK[3:]
        action, state = self.act(TAG, holes, ["r 2000"], [20000, 20000, 2000] + [20000] * 6)
        self.assertEqual(action, CALL)
        self.assertEqual(state.bets[3], 2000)

    def test_short_depth_opens_smaller(self):
        action, state = self.act(TAG, JUNK + ["AsKd"], ["f"] * 6, stacks=[6000] * 9)  # 30BB
        self.assertEqual(action, RAISE)
        self.assertEqual(state.bets[8], 400)  # 숏 구간은 2BB
        action, state = self.act(TAG, JUNK + ["AsKd"], ["f"] * 6)  # 100BB
        self.assertEqual(state.bets[8], 500)  # 라이브 필드처럼 2.5BB

    def test_short_stack_pushes(self):
        action, state = self.act(TAG, JUNK + ["Ad7c"], ["f"] * 6, stacks=[20000] * 8 + [2000])
        self.assertEqual(action, RAISE)
        self.assertEqual(state.stacks[8], 0)


class EquityTableTest(unittest.TestCase):
    def test_known_matchups(self):
        from simulations.equity import equity
        # 잘 알려진 프리플랍 올인 에퀴티(2000판 몬테카를로라 약 ±1%, 3배 여유를 둔다)
        self.assertAlmostEqual(equity("AA", "KK"), 0.82, delta=0.035)
        self.assertAlmostEqual(equity("AKo", "QQ"), 0.43, delta=0.035)
        self.assertAlmostEqual(equity("A5s", "KK"), 0.32, delta=0.035)
        self.assertAlmostEqual(equity("22", "AKo"), 0.52, delta=0.035)
        self.assertAlmostEqual(equity("QQ", "AKo") + equity("AKo", "QQ"), 1.0, places=3)


if __name__ == "__main__":
    unittest.main()
