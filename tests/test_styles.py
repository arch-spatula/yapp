import random
import unittest
import warnings

from pokerkit import NoLimitTexasHoldem

import bots.styles as styles
from bots.styles import (BALANCED_REG, FISH, GLASS_CANNON, LAG, MANIAC, NIT, STATION, TAG, TILT_HANDS, StyleBot,
                         combine, draw_outs, made_strength)
from simulations.cash import run_cash
from simulations.hand import AUTOMATIONS, chip_divmod
from simulations.tournament import load_structure

# 습관은 어울리는 기본 성향에 붙여서 쓴다.
CHECK_RAISER = combine(TAG, styles.CHECK_RAISER)
DONK_BETTOR = combine(FISH, styles.DONK_BETTOR)
MIN_RAISER = combine(TAG, styles.MIN_RAISER)
TILTER = combine(TAG, styles.TILTER)
BUBBLE_NIT = combine(TAG, styles.BUBBLE_NIT)
SHORT_STACKER = combine(TAG, styles.SHORT_STACKER)
FIT_OR_FOLD = combine(TAG, styles.FIT_OR_FOLD)

# 정해 둔 카드를 돌리면 자동으로 태운 카드와 겹친다는 경고가 나온다. 판정에는 영향이 없다.
warnings.filterwarnings("ignore", "A card being dealt")


def flop_state(holes, board, stacks=None):
    """각자 20,000으로 시작해 프리플랍 첫 행동자가 600으로 레이즈하고 모두 콜한 뒤 board가 깔린 상태.

    헤즈업이면 0번이 BB이고 플랍에서 먼저 행동한다. 3인이면 2번(버튼)이 레이저, 0번(SB)이 플랍 첫 행동자다.
    """
    game = NoLimitTexasHoldem(AUTOMATIONS, False, 0, (100, 200), 200, divmod=chip_divmod)
    state = game(stacks or [20000] * len(holes), len(holes))
    for hole in holes:
        state.deal_hole(hole)
    state.complete_bet_or_raise_to(600)
    while state.actor_index is not None and state.street_index == 0:
        state.check_or_call()
    state.deal_board(board)
    return state


def limped_flop(holes, board):
    """헤즈업 100/200에서 버튼(1번)이 림프하고 BB(0번)가 체크한 뒤 board가 깔린 상태. 플랍에서 0번이 먼저 행동한다."""
    game = NoLimitTexasHoldem(AUTOMATIONS, False, 0, (100, 200), 200, divmod=chip_divmod)
    state = game([20000, 20000], 2)
    for hole in holes:
        state.deal_hole(hole)
    state.check_or_call()
    state.check_or_call()
    state.deal_board(board)
    return state


def utg_vs_bb_flop(hand, board):
    """9인 100/200에서 UTG(2번)가 hand로 500 오픈하고 BB(1번)만 콜한 뒤 board가 깔리고 BB가 체크한 상태."""
    game = NoLimitTexasHoldem(AUTOMATIONS, False, 0, (100, 200), 200, divmod=chip_divmod)
    state = game([20000] * 9, 9)
    for hole in ["3s3d", "8s8d", hand, "9s9d", "TsTd", "JsJd", "QsQd", "4s4d", "5s5d"]:
        state.deal_hole(hole)
    state.complete_bet_or_raise_to(500)
    while state.actor_index != 1:
        state.fold()
    state.check_or_call()
    state.deal_board(board)
    state.check_or_call()
    return state


class DrawOutsTest(unittest.TestCase):
    def test_draws(self):
        cases = {
            ("AsKs", "Qs7s2d"): 9,  # 플러시 드로우
            ("9s8d", "7c6h2d"): 8,  # 양방향 스트레이트
            ("9s8d", "6c5h2d"): 4,  # 거트샷(7)
            ("9s8s", "7s6h2s"): 15,  # 플러시 드로우 + 양방향
            ("AsKd", "QcJh2d"): 4,  # 브로드웨이 거트샷(T)
            ("Ad2c", "3s4h9d"): 4,  # A를 1로 쓰는 거트샷(5)
            ("AhKd", "QsJsTs"): 0,  # 이미 스트레이트
            ("2h7d", "AsKsQs"): 0,  # 보드에만 있는 드로우는 내 것이 아니다
        }
        for (hole, board), outs in cases.items():
            self.assertEqual(draw_outs(flop_state([hole, "8h8c"], board), 0), outs, (hole, board))

    def test_river_has_no_outs(self):
        state = flop_state(["AsKs", "8h8c"], "Qs7s2d")
        runout = iter(["3d", "4c"])
        while len(list(state.get_board_cards(0))) < 5:
            if state.can_deal_board():
                state.deal_board(next(runout))
            else:
                state.check_or_call()
        self.assertEqual(draw_outs(state, 0), 0)


class MadeStrengthTest(unittest.TestCase):
    def strength(self, hole, board):
        state = flop_state([hole, "8h8c"], board[:6])
        for card in (board[6:8], board[8:10]):
            if card:
                while not state.can_deal_board():
                    state.check_or_call()
                state.deal_board(card)
        return made_strength(state, 0)

    def test_board_only_hands_are_not_mine(self):
        self.assertEqual(self.strength("2c3d", "9sTdJhQcKd"), 0)  # 보드 스트레이트
        self.assertEqual(self.strength("2c3d", "AhKhQh7h4h"), 0)  # 보드 플러시
        self.assertEqual(self.strength("2c3d", "KsKh5d5cJs"), 0)  # 보드 투 페어
        self.assertEqual(self.strength("2c3d", "7s7h7d"), 0)  # 보드 트립스
        self.assertEqual(self.strength("2c3d", "9sTsJsQsKs"), 0)  # 보드 스트레이트 플러시
        self.assertEqual(self.strength("Ah2c", "KsKh5d5cJs"), 0)  # 키커만 나아진 투 페어

    def test_my_cards_improve_the_board(self):
        self.assertEqual(self.strength("5h5s", "KsKd5d"), 6)  # 보드 페어 위의 풀하우스
        self.assertEqual(self.strength("AsKs", "Ks7d2c"), 1)  # 탑 페어
        self.assertEqual(self.strength("2h3h", "AhKhQh7h4c"), 5)  # 내 카드로 만든 플러시
        self.assertEqual(self.strength("TcJd", "5s6h7d8c9s"), 4)  # 보드 스트레이트 위의 넛 스트레이트
        self.assertEqual(self.strength("As2d", "KsQs9s5s3s"), 5)  # 보드 플러시 위의 넛 플러시
        self.assertEqual(self.strength("3h4d", "2s2h2d3c3s"), 6)  # 33322 > 보드 22233
        self.assertEqual(self.strength("QcQd", "5s5h4d4cAs"), 1)  # 투 페어 보드 위의 더 높은 투 페어(보드 페어라 한 등급 내림)
        self.assertEqual(self.strength("QcQd", "5s5h4d4c"), 1)  # 보드 4장도 같다


class StyleBehaviorTest(unittest.TestCase):
    def test_draw_folds_to_big_overbet(self):
        # 플랍 플러시 드로우(두 장 9아웃 ≈ 36%)로는 팟 2배 베팅(필요 승률 40%)에 콜하지 않는다.
        state = flop_state(["As3s", "8h8c"], "Qs7s2d")
        state.check_or_call()
        state.complete_bet_or_raise_to(2400)
        StyleBot(TAG, random.Random(0)).act(state)
        self.assertFalse(state.statuses[0])

    def test_flop_draws_call_three_quarter_pot(self):
        # 플랍에서는 턴·리버 두 장을 본다(아웃 × 4%): 플러시 드로우(65h)·양방향(87d)은 3/4 팟 벳에 접지 않는다
        for hand, board in (("6h5h", "Kh9h2c"), ("8d7d", "9c6s2h")):
            for seed in range(30):
                state = flop_state([hand, "3s4c"], board)
                state.check_or_call()
                state.complete_bet_or_raise_to(900)
                StyleBot(BALANCED_REG, random.Random(seed)).act(state)
                self.assertTrue(state.statuses[0], (hand, seed))

    def test_check_raise_intent_ends_with_hand(self):
        bot = StyleBot(CHECK_RAISER, random.Random(0))
        bot._check_raise = (123, 1)
        bot.hand_over(_quiet_state())
        self.assertIsNone(bot._check_raise)

    def test_draws_call_with_pot_odds(self):
        # 하이카드에 플러시 드로우(플랍에서는 두 장 9아웃 ≈ 36%). 팟 1,200에 300 베팅이면 콜에 필요한 승률은 약 17%다.
        state = flop_state(["As3s", "8h8c"], "Qs7s2d")
        state.check_or_call()  # 0번 체크
        state.complete_bet_or_raise_to(300)  # 1번 베팅
        StyleBot(TAG, random.Random(0)).act(state)
        self.assertTrue(state.statuses[0])  # 폴드하지 않았다
        self.assertEqual(state.street_index, 2)  # 콜로 턴에 넘어갔다

    def test_donk_bettor_leads_into_raiser(self):
        bets = 0
        for seed in range(50):
            state = flop_state(["7h2c", "8h8c", "QdJd"], "Ks9c4d")  # 3인, 버튼(2번)이 프리플랍 레이저
            StyleBot(DONK_BETTOR, random.Random(seed)).act(state)
            bets += type(state.operations[-1]).__name__ == "CompletionBettingOrRaisingTo"
        self.assertGreater(bets, 15)  # 아무것도 없는 패로도 레이저 앞에서 자주 먼저 베팅한다

    def test_min_raiser_opens_minimum(self):
        game = NoLimitTexasHoldem(AUTOMATIONS, False, 0, (100, 200), 200, divmod=chip_divmod)
        state = game([20000] * 3, 3)
        for hole in ("2c3d", "4h5h", "AsAh"):
            state.deal_hole(hole)
        StyleBot(MIN_RAISER, random.Random(0)).act(state)  # 버튼, AA
        self.assertEqual(state.bets[2], 400)

    def test_tilter_turns_maniac_after_big_loss(self):
        bot = StyleBot(TILTER, random.Random(0))
        state = flop_state(["7h2c", "AsAh"], "AdKcQh")
        bot._seat = 0  # 0번 자리에서 행동한 것으로 둔다
        state.complete_bet_or_raise_to(1000)  # 0번 베팅
        state.complete_bet_or_raise_to(19400)  # 1번 올인
        state.check_or_call()  # 0번이 콜하고 진다
        runout = iter(["3s", "4s"])
        while state.status:
            state.deal_board(next(runout))
        bot.hand_over(state)
        self.assertEqual(bot.playing, MANIAC)
        self.assertEqual(bot.style, TILTER)
        for _ in range(TILT_HANDS):
            bot.hand_over(_quiet_state())
        self.assertEqual(bot.playing, TILTER)

    def test_bubble_nit_tightens_only_on_bubble(self):
        bot = StyleBot(BUBBLE_NIT, random.Random(0))
        # 버튼 55는 평소 오픈 레인지(44%)에 있지만 버블에서 좁힌 레인지(15%)에는 없다.
        def open_with_55():
            game = NoLimitTexasHoldem(AUTOMATIONS, False, 0, (100, 200), 200, divmod=chip_divmod)
            state = game([20000] * 3, 3)
            for hole in ("2c3d", "4h5h", "5s5d"):
                state.deal_hole(hole)
            bot.act(state)
            return state.bets[2]
        self.assertEqual(open_with_55(), 500)  # 2.5BB 오픈
        bot.bubble(True)
        self.assertEqual(open_with_55(), 0)

    def test_short_stacker_buys_quarter(self):
        structure = load_structure("simulations/structures/cash-9max.toml")
        rng = random.Random(0)
        bots = {"숏": StyleBot(SHORT_STACKER, rng), "탁": StyleBot(TAG, rng)}
        self.assertEqual(bots["숏"].buy_in_amount(structure["buy_in"]), structure["buy_in"] // 4)
        net = run_cash(structure, bots, 50, rng)
        self.assertEqual(sum(net.values()), 0)


class BlindDefenseTest(unittest.TestCase):
    def bb_action(self, style, hand, opener=8, open_to=400):
        """9인 100/200에서 opener(8=버튼, 2=UTG)가 open_to로 오픈하고 나머지가 폴드한 뒤 BB(1번)의 행동."""
        game = NoLimitTexasHoldem(AUTOMATIONS, False, 0, (100, 200), 200, divmod=chip_divmod)
        state = game([20000] * 9, 9)
        for i in range(9):
            state.deal_hole(hand if i == 1 else ["2c2d", "3c3d", "4c4d", "5c5d", "6c6d", "7c7d", "8c8d", "9c9d", "TcTd"][i])
        while state.actor_index != 1:
            state.complete_bet_or_raise_to(open_to) if state.actor_index == opener else state.fold()
        before = len(state.operations)
        StyleBot(style, random.Random(0)).act(state)
        return type(state.operations[before]).__name__

    def test_bb_defends_by_pot_odds(self):
        # 2BB 버튼 오픈: 약한 A·K 오프수트도 가격이 맞아 받고, 72o는 접는다
        self.assertEqual(self.bb_action(TAG, "Ah8c"), "CheckingOrCalling")
        self.assertEqual(self.bb_action(TAG, "Kh5c"), "CheckingOrCalling")
        self.assertEqual(self.bb_action(TAG, "7h2c"), "Folding")
        # 같은 핸드도 오픈이 크면(5BB) 가격이 나빠 접고, 앞자리(UTG) 오픈은 레인지가 강해 접는다
        self.assertEqual(self.bb_action(TAG, "Kh5c", open_to=1000), "Folding")
        self.assertEqual(self.bb_action(TAG, "Kh5c", opener=2), "Folding")

    def ante_game(self, ante):
        """9인 400/800, 100BB. ante면 BB가 800 앤티를 낸다."""
        game = NoLimitTexasHoldem(AUTOMATIONS, False, {1: 800} if ante else 0, (400, 800), 800, divmod=chip_divmod)
        return game([80000] * 9, 9)

    def test_opens_smaller_with_ante(self):
        # UTG(2번) TAG가 AA로 오픈: 앤티가 없으면 2.5BB(2,000), BB 앤티가 있으면 2.2BB(1,760이 칩 단위로 1,800)
        for ante, size in ((False, 2000), (True, 1800)):
            state = self.ante_game(ante)
            for i in range(9):
                state.deal_hole("AhAs" if i == 2 else ["2c2d", "3c3d", "", "5c5d", "6c6d", "7c7d", "8c8d", "9c9d", "TcTd"][i])
            StyleBot(TAG, random.Random(0)).act(state)
            self.assertEqual(state.operations[-1].amount, size)

    def test_bb_defends_utg_open_with_ante(self):
        # BB 앤티 경기에서 UTG가 2.2BB(1,800)로 오픈하고 모두 접으면 TAG의 BB는 레인지의 40% 안팎을 지킨다
        from bots.blind_equity import DECK, combos_of
        from bots.ranges import HANDS, combos
        kept = 0
        for hand in HANDS:
            combo = combos_of(hand)[0]
            rest = iter(c for c in DECK if c not in combo)
            state = self.ante_game(True)
            for i in range(9):
                state.deal_hole("".join(combo) if i == 1 else next(rest) + next(rest))
            while state.actor_index != 1:
                state.complete_bet_or_raise_to(1800) if state.actor_index == 2 else state.fold()
            before = len(state.operations)
            StyleBot(TAG, random.Random(0)).act(state)
            kept += combos(hand) * (type(state.operations[before]).__name__ != "Folding")
        self.assertGreaterEqual(kept / 1326, 0.37)

    def sb_action(self, style, hand, stack=20000):
        """9인 100/200(앤티 없음)에서 앞이 모두 폴드한 뒤 SB(0번)의 행동."""
        game = NoLimitTexasHoldem(AUTOMATIONS, False, 0, (100, 200), 200, divmod=chip_divmod)
        state = game([stack] * 9, 9)
        for i in range(9):
            state.deal_hole(hand if i == 0 else ["", "3c3d", "4c4d", "5c5d", "6c6d", "7c7d", "8c8d", "9c9d", "TcTd"][i])
        while state.actor_index != 0:
            state.fold()
        before = len(state.operations)
        StyleBot(style, random.Random(0)).act(state)
        return type(state.operations[before]).__name__

    def test_sb_steals_or_completes_when_folded_to(self):
        # 블라인드 대 블라인드: K7o는 레이즈, J6o는 0.5BB를 더 내고 들어가고, 72o만 접는다. 닛도 A5o·T8o는 들어간다
        self.assertEqual(self.sb_action(TAG, "Kh7c"), "CompletionBettingOrRaisingTo")
        self.assertEqual(self.sb_action(TAG, "Jh6c"), "CheckingOrCalling")
        self.assertEqual(self.sb_action(NIT, "Ah5c"), "CheckingOrCalling")
        self.assertEqual(self.sb_action(NIT, "Th8c"), "CheckingOrCalling")
        self.assertEqual(self.sb_action(TAG, "7h2c"), "Folding")
        # 10BB 푸시폴드: SB에서는 K5o도 올인한다
        action = self.sb_action(TAG, "Kh5c", stack=2000)
        self.assertEqual(action, "CompletionBettingOrRaisingTo")

    def vs_shove(self, style, hand, shove_bb, stack_bb=100, bubble=False):
        """9인 100/200에서 CO(7번)가 shove_bb BB로 올인하고 버튼(8번, stack_bb BB)이 받는 행동."""
        game = NoLimitTexasHoldem(AUTOMATIONS, False, 0, (100, 200), 200, divmod=chip_divmod)
        stacks = [20000] * 9
        stacks[7], stacks[8] = shove_bb * 200, stack_bb * 200
        state = game(stacks, 9)
        for i in range(9):
            state.deal_hole(hand if i == 8 else ["2c2d", "3c3d", "4c4d", "5c5d", "6c6d", "7c7d", "8c8d", "9c9d", ""][i])
        while state.actor_index != 8:
            state.complete_bet_or_raise_to(shove_bb * 200) if state.actor_index == 7 else state.fold()
        bot = StyleBot(style, random.Random(0))
        bot.bubble(bubble)
        before = len(state.operations)
        bot.act(state)
        return type(state.operations[before]).__name__

    def test_calls_short_shoves_by_pot_odds(self):
        # 3BB 올인에는 A7o, 2BB 올인에는 K6o도 콜하고, 10BB 올인에는 같은 K6o를 접는다(덮는 쪽 여유를 줘도 모자라다)
        self.assertEqual(self.vs_shove(TAG, "Ah7c", 3), "CheckingOrCalling")
        self.assertEqual(self.vs_shove(TAG, "Kh6c", 2), "CheckingOrCalling")
        self.assertEqual(self.vs_shove(TAG, "Kh6c", 10), "Folding")
        # 깊게 덮는 쪽은 버블 닛이라도 버블에서 AKo로 짧은 올인을 받는다. 덮지 못하면 버블에서 사린다
        self.assertEqual(self.vs_shove(BUBBLE_NIT, "AhKc", 3, bubble=True), "CheckingOrCalling")
        self.assertEqual(self.vs_shove(BUBBLE_NIT, "Ah9c", 8, stack_bb=12, bubble=True), "Folding")

    def test_equity_table_covers_open_and_push_ranges(self):
        # 오픈 자리와 푸시 레인지마다 169가지 핸드 에쿼티가 있다(레인지를 바꾸면 python -m bots.blind_equity로 다시 만든다)
        from bots.blind_equity import TARGETS
        from bots.ranges import HANDS
        self.assertEqual(set(styles.BLIND_EQUITY), set(TARGETS))
        for table in styles.BLIND_EQUITY.values():
            self.assertEqual(set(table), set(HANDS))
        self.assertGreater(styles.BLIND_EQUITY["BTN"]["A8o"], styles.BLIND_EQUITY["UTG"]["A8o"])  # 넓은 레인지 상대로 더 높다

    def test_tight_styles_still_defend_small_opens(self):
        # 닛·유리대포도 블라인드에서 2BB 오픈에 받을 핸드는 받는다(레귤러보다 좁을 뿐)
        for style in (NIT, GLASS_CANNON):
            self.assertEqual(self.bb_action(style, "Kh9c"), "CheckingOrCalling")
            self.assertEqual(self.bb_action(style, "9h6c"), "Folding")


def preflop(actions, hand, me, stacks=None, players=9):
    """9인 100/200에서 actions(자리 → 'f', 'c', 금액)대로 진행한 뒤 me 자리에 hand를 주고 상태를 돌려준다.

    actions에 없는 자리는 폴드한다. 0=SB, 1=BB, 2=UTG, ..., 7=CO, 8=BTN.
    """
    game = NoLimitTexasHoldem(AUTOMATIONS, False, 0, (100, 200), 200, divmod=chip_divmod)
    state = game(stacks or [20000] * players, players)
    fillers = iter(["2c2d", "3c3d", "4c4d", "5c5d", "6c6d", "7c7d", "8c8d", "9c9d", "TcTd"])
    for i in range(players):
        state.deal_hole(hand if i == me else next(fillers))
    todo = list(actions)
    while state.actor_index != me or todo and todo[0][0] == me:
        i = state.actor_index
        if todo and todo[0][0] == i:
            act = todo.pop(0)[1]
            state.check_or_call() if act == "c" else state.complete_bet_or_raise_to(act)
        else:
            state.fold()
    return state


def decide(style, state, seed=0, bubble=False):
    bot = StyleBot(style, random.Random(seed))
    bot.bubble(bubble)
    before = len(state.operations)
    bot.act(state)
    op = state.operations[before]
    return type(op).__name__, getattr(op, "amount", None)


class SavvyPreflopTest(unittest.TestCase):
    def test_cold_three_bet_is_narrow(self):
        # UTG 오픈, CO 3벳을 버튼이 콜드로 받는다: 99는 접고(오프너라면 콜할 핸드), JJ는 콜, QQ는 콜드 4벳
        spot = [(2, 500), (7, 1500)]
        self.assertEqual(decide(TAG, preflop(spot, "9h9s", 8))[0], "Folding")
        self.assertEqual(decide(TAG, preflop(spot, "JhJs", 8))[0], "CheckingOrCalling")
        self.assertEqual(decide(TAG, preflop(spot, "QhQs", 8))[0], "CompletionBettingOrRaisingTo")

    def test_implied_odds_call_in_position(self):
        # 100BB 버튼은 UTG 오픈에 55·A7s로 콜한다(셋·플러시 임플라이드 오즈). 20BB이거나 뒤에 사람이 많은 LJ면 접는다
        self.assertEqual(decide(TAG, preflop([(2, 500)], "5h5s", 8))[0], "CheckingOrCalling")
        self.assertEqual(decide(TAG, preflop([(2, 500)], "Ah7h", 8))[0], "CheckingOrCalling")
        self.assertEqual(decide(TAG, preflop([(2, 500)], "5h5s", 8, [4000] * 9))[0], "Folding")
        self.assertEqual(decide(TAG, preflop([(2, 500)], "5h5s", 5))[0], "Folding")

    def test_overcall_three_bet_with_suited_connector_after_a_caller(self):
        # CO 오픈, 버튼 3벳, SB 콜 → BB가 100BB로 76s를 오버콜한다. 콜러가 없으면 접는다. 피쉬형이 아닌 숙련 성향만
        self.assertEqual(decide(TAG, preflop([(7, 500), (8, 1500), (0, "c")], "7h6h", 1))[0], "CheckingOrCalling")
        self.assertEqual(decide(TAG, preflop([(7, 500), (8, 1500)], "7h6h", 1))[0], "Folding")

    def test_polar_three_bet_bluffs_only_vs_late_opens(self):
        late = {decide(BALANCED_REG, preflop([(7, 500)], "Kh7h", 8), seed)[0] for seed in range(30)}
        early = {decide(BALANCED_REG, preflop([(2, 500)], "Kh7h", 8), seed)[0] for seed in range(30)}
        self.assertEqual(late, {"CompletionBettingOrRaisingTo", "Folding"})  # 섞는다
        self.assertEqual(early, {"Folding"})

    def test_squeeze_bluffs_against_one_caller(self):
        # 버튼 오픈에 SB가 콜하면 BB가 K7s로 섞어 스퀴즈한다(4배). UTG 오픈에 콜이면 블러프 스퀴즈는 없다
        late = {decide(BALANCED_REG, preflop([(8, 500), (0, "c")], "Kh7h", 1), seed) for seed in range(30)}
        self.assertIn(("CompletionBettingOrRaisingTo", 2000), late)
        early = {decide(BALANCED_REG, preflop([(2, 500), (0, "c")], "Kh7h", 1), seed)[0] for seed in range(30)}
        self.assertNotIn("CompletionBettingOrRaisingTo", early)

    def test_reshove_at_twenty_bb(self):
        # 20BB 버튼이 CO 오픈에 A9o로 바로 올인한다(3벳·폴드 대신)
        stacks = [20000] * 9
        stacks[8] = 4000
        self.assertEqual(decide(TAG, preflop([(7, 500)], "Ah9c", 8, stacks)), ("CompletionBettingOrRaisingTo", 4000))

    def test_limp_shove_with_premiums_when_short(self):
        stacks = [20000] * 9
        stacks[2] = 2400  # UTG 12BB
        moves = {decide(BALANCED_REG, preflop([], "AhAs", 2, stacks), seed)[0] for seed in range(30)}
        self.assertIn("CheckingOrCalling", moves)  # 가끔 림프한다
        # 림프한 뒤 레이즈를 받으면 올인한다
        state = preflop([(2, "c"), (7, 500)], "AhAs", 2, stacks)
        self.assertEqual(decide(BALANCED_REG, state), ("CompletionBettingOrRaisingTo", 2400))
        self.assertEqual({decide(FISH, preflop([], "AhAs", 2, stacks), seed)[0] for seed in range(30)},
                         {"CompletionBettingOrRaisingTo"})  # 숙련되지 않은 성향은 하지 않는다

    def test_bubble_chip_leader_opens_wider(self):
        stacks = [20000] * 9
        stacks[7] = 60000  # CO가 테이블 칩리더
        self.assertEqual(decide(TAG, preflop([], "Ah6c", 7, stacks))[0], "Folding")
        self.assertEqual(decide(TAG, preflop([], "Ah6c", 7, stacks), bubble=True)[0], "CompletionBettingOrRaisingTo")


class SavvyPostflopTest(unittest.TestCase):
    def test_semi_bluff_raise_with_flush_draw(self):
        # 헤즈업 플랍에서 BB(0번)가 체크, 버튼(1번)이 베팅 → BB가 플러시 드로우로 가끔 체크레이즈한다
        moves = set()
        for seed in range(30):
            state = flop_state(["Ah5h", "KsKd"], "9h4h2c")
            state.check_or_call()
            state.complete_bet_or_raise_to(800)
            moves.add(decide(TAG, state, seed)[0])
        self.assertIn("CompletionBettingOrRaisingTo", moves)

    def test_small_bet_on_dry_flop_and_big_on_wet(self):
        # 프리플랍 레이저(버튼, 1번)가 BB의 체크를 받고 탑페어(AK)로 C벳: 마른 K72 레인보우는 1/3 팟, 젖은 KT9 투톤은 3/4 팟
        sizes, pots = {}, {}
        for board in ("Kc7s2h", "KhTh9c"):
            for seed in range(30):
                state = flop_state(["3s4s", "AdKd"], board)
                state.check_or_call()
                pots[board] = state.total_pot_amount
                kind, amount = decide(TAG, state, seed)
                if kind == "CompletionBettingOrRaisingTo":
                    sizes[board] = amount
                    break
        self.assertAlmostEqual(sizes["Kc7s2h"], pots["Kc7s2h"] / 3, delta=100)
        self.assertAlmostEqual(sizes["KhTh9c"], pots["KhTh9c"] * 3 / 4, delta=100)

    def test_savvy_check_raise_needs_top_pair(self):
        # 림프 팟 헤즈업 플랍에서 BB(0번)가 먼저 행동한다. 숙련된 체크레이저는 언더페어(55)로는 체크레이즈를 노리지 않고
        # 탑페어(KQ)로는 노린다
        def plans(hand):
            planned = 0
            for seed in range(40):
                bot = StyleBot(CHECK_RAISER, random.Random(seed))
                bot.act(limped_flop([hand, "3s4c"], "KhTc8d"))
                planned += bot._check_raise is not None
            return planned
        self.assertEqual(plans("5c5d"), 0)
        self.assertGreater(plans("KdQs"), 0)

    def test_turn_check_raise_bluff_then_river_pot_bet(self):
        # 헤즈업: BB(0번)가 턴에서 체크하고 버튼이 벳 → 숙련된 성향은 거트샷(JT on K-9-4-2)으로도 가끔 체크레이즈한다
        def turn_spot(hole):
            state = flop_state([hole, "AsQd"], "Ks9c4d")
            state.check_or_call()
            state.check_or_call()
            state.deal_board("2h")
            state.check_or_call()
            state.complete_bet_or_raise_to(800)
            return state
        raised = 0
        for seed in range(100):
            state, bot = turn_spot("JhTh"), StyleBot(BALANCED_REG, random.Random(seed))
            bot.act(state)
            if type(state.operations[-1]).__name__ == "CompletionBettingOrRaisingTo":
                raised += 1
                self.assertTrue(bot._turn_xr)
        self.assertGreater(raised, 10)

        # 콜을 받은 리버: 놓친 드로우는 자주, 투페어 이상은 늘 팟 크기로 먼저 걸고, 원페어는 체크한다
        def river(hole, seed):
            state, bot = turn_spot(hole), StyleBot(BALANCED_REG, random.Random(seed))
            state.complete_bet_or_raise_to(2400)
            state.check_or_call()
            state.deal_board("3c")
            pot, ops = state.total_pot_amount, len(state.operations)
            bot._turn_xr = True
            bot.act(state)
            op = state.operations[ops]
            return getattr(op, "amount", 0) / pot if type(op).__name__ == "CompletionBettingOrRaisingTo" else 0
        bluffs = [river("JhTh", seed) for seed in range(100)]
        self.assertTrue(40 < sum(1 for r in bluffs if r) < 90)
        self.assertTrue(all(r == 0 or abs(r - 1) < 0.05 for r in bluffs))
        self.assertAlmostEqual(river("Kh9h", 0), 1, delta=0.05)  # 투페어
        self.assertEqual({river("Qh9h", seed) for seed in range(30)}, {0})  # 세컨드 페어

    def test_board_edges(self):
        # UTG 오픈 대 BB 콜: 654에서 UTG는 오버페어로 레인지가 앞서지만 넛(투페어·셋·스트레이트)은 BB가 많다.
        # K72에서는 UTG가 레인지로 앞서고 넛도 밀리지 않는다. 헤즈업 버튼 대 BB의 KT9는 비슷하다
        rng, nut = styles.flop_edges("UTG+2", "BB", ("6h", "5h", "4c"))
        self.assertGreaterEqual(rng, styles.RANGE_EDGE)
        self.assertLessEqual(nut, -styles.NUT_EDGE)
        rng, nut = styles.flop_edges("UTG+2", "BB", ("Kc", "7s", "2h"))
        self.assertGreaterEqual(rng, styles.RANGE_EDGE)
        self.assertGreater(nut, -styles.NUT_EDGE)
        rng, nut = styles.flop_edges("BTN/SB", "BB", ("Kh", "Th", "9c"))
        self.assertLess(abs(rng), styles.RANGE_EDGE)
        self.assertGreater(nut, -styles.NUT_EDGE)

    def test_flop_strength_matches_hand_strength(self):
        # flop_edges가 쓰는 빠른 계산은 hand_strength와 같다(페어·트립스 보드, 플러시·스트레이트·휠 보드 포함)
        from bots.blind_equity import DECK
        for board in (["6h", "5h", "4c"], ["Qs", "Qd", "5h"], ["7c", "7d", "7h"], ["As", "Ts", "6s"], ["Ad", "2c", "3h"]):
            for i, a in enumerate(DECK):
                for b in DECK[i + 1:]:
                    if a not in board and b not in board:
                        self.assertEqual(styles.flop_strength([a, b], board), styles.hand_strength([a, b], board),
                                         (a, b, board))

    def test_small_cbet_when_caller_has_nut_advantage(self):
        # UTG가 BB의 체크를 받고 AA로 C벳: 654 투톤은 젖은 보드지만 넛은 BB가 많아 1/3 팟으로 작게 친다
        for seed in range(30):
            state = utg_vs_bb_flop("AcAd", "6h5h4c")
            pot = state.total_pot_amount
            kind, amount = decide(TAG, state, seed)
            if kind == "CompletionBettingOrRaisingTo":
                break
        self.assertAlmostEqual(amount, pot / 3, delta=100)

    def test_bluff_cbet_follows_board_edges(self):
        # UTG가 에어(QJ)로 C벳 블러프: 레인지가 앞서고 넛도 밀리지 않는 K72에서는 자주, BB의 넛이 많은 654에서는 덜 친다
        def bets(board):
            return sum(decide(TAG, utg_vs_bb_flop("QcJh", board), seed)[0] == "CompletionBettingOrRaisingTo"
                       for seed in range(200))
        self.assertGreater(bets("Kc7s2h"), bets("6h5h4c") + 25)

    def test_checks_weak_pair_on_later_streets(self):
        # 레이저(버튼)가 플랍 A53에 C벳·콜을 받은 뒤 턴: 22(언더페어)는 A가 페어가 된 턴에도, 블랭크 턴에도 체크한다.
        # 탑페어(AT)는 밸류 벳한다
        def turn(hand, card, seed):
            state = flop_state(["3dQc", hand], "5sAc3c")
            state.check_or_call()
            state.complete_bet_or_raise_to(300)
            state.check_or_call()
            state.deal_board(card)
            state.check_or_call()
            return decide(TAG, state, seed)[0]
        for card in ("As", "8d"):
            self.assertEqual({turn("2d2h", card, seed) for seed in range(30)}, {"CheckingOrCalling"})
        self.assertEqual({turn("AdTd", "8d", seed) for seed in range(30)}, {"CompletionBettingOrRaisingTo"})

    def test_floats_small_flop_bet(self):
        # BB(0번)가 플랍 K72에서 체크 후 400(팟 1,200의 1/3)을 받으면 A 하이(AQ)로 가끔 콜한다. 팟 크기 벳이나 Q6 같은 에어는 접는다
        def facing(hand, bet, seed):
            state = flop_state([hand, "3s4s"], "Kc7s2h")
            state.check_or_call()
            state.complete_bet_or_raise_to(bet)
            return decide(TAG, state, seed)[0]
        self.assertEqual({facing("AdQh", 400, seed) for seed in range(40)}, {"CheckingOrCalling", "Folding"})
        self.assertEqual({facing("AdQh", 1200, seed) for seed in range(40)}, {"Folding"})
        self.assertEqual({facing("Qd6h", 400, seed) for seed in range(40)}, {"Folding"})

    def test_defends_top_pair_against_flop_raise_only(self):
        # 레이저(버튼)가 탑페어로 C벳하고 레이즈를 받으면 플랍에서는 콜, 턴 레이즈에는 접는다
        state = flop_state(["3s4s", "AdKd"], "Kc7s2h")
        state.check_or_call()
        state.complete_bet_or_raise_to(400)
        state.complete_bet_or_raise_to(1200)
        self.assertEqual(decide(TAG, state)[0], "CheckingOrCalling")
        state = flop_state(["3s4s", "AdKd"], "Kc7s2h")
        state.check_or_call()
        state.check_or_call()
        state.deal_board("5d")
        state.check_or_call()
        state.complete_bet_or_raise_to(800)
        state.complete_bet_or_raise_to(2400)
        self.assertEqual(decide(TAG, state)[0], "Folding")

    def test_folds_weak_pair_to_big_river_bet(self):
        # BB(0번)의 세컨드 페어(7): 리버에서 팟 크기 벳에는 접고 1/4 팟 벳에는 콜한다. 히어로 콜러는 큰 벳에도 자주 콜한다
        def facing(style, bet, seed=0):
            state = flop_state(["7d6c", "3s4s"], "Kc7s2h")
            for card in ("Td", "Jh"):
                state.check_or_call()
                state.check_or_call()
                state.deal_board(card)
            state.check_or_call()
            state.complete_bet_or_raise_to(bet)
            return decide(style, state, seed)[0]
        self.assertEqual(facing(TAG, 1200), "Folding")
        self.assertEqual(facing(TAG, 300), "CheckingOrCalling")
        self.assertIn("CheckingOrCalling", {facing(combine(TAG, styles.HERO_CALLER), 1200, seed) for seed in range(20)})
        self.assertEqual(facing(TAG, 750), "Folding")  # 2/3 팟 벳이 칩 단위로 반올림돼 조금 작아도 큰 벳이다

    def test_folds_weak_pair_to_big_turn_bet(self):
        # BB(0번)의 세컨드 페어(7): 턴에서 2/3 팟 벳을 받으면 접고, 1/4 팟 벳에는 콜한다. 탑페어(KQ)는 큰 벳에도 콜한다.
        # 숙련되지 않은 성향(피쉬)은 약한 페어로도 따라간다
        def facing(style, hand, bet, seed=0):
            state = flop_state([hand, "3s4s"], "Kc7s2h")
            state.check_or_call()
            state.check_or_call()
            state.deal_board("Td")
            state.check_or_call()
            state.complete_bet_or_raise_to(bet)
            return decide(style, state, seed)[0]
        self.assertEqual({facing(TAG, "7d6c", 800, seed) for seed in range(20)}, {"Folding"})
        self.assertEqual(facing(TAG, "7d6c", 300), "CheckingOrCalling")
        self.assertEqual(facing(TAG, "KdQh", 800), "CheckingOrCalling")
        self.assertEqual(facing(FISH, "7d6c", 800), "CheckingOrCalling")

    def test_counterfeited_two_pair(self):
        # 레이저(버튼)가 A75 플랍에 투페어. 턴 2·리버 2로 보드가 페어가 되면 75는 7 원페어(A 원페어가 AA22로 이긴다)라
        # 체크를 받으면 체크, 팟 벳(리버 리드)에는 레이즈하지 않고 접는다. A7은 AA77로 그대로 이기니 밸류 벳한다
        def river(hand, bet, seed):
            state = flop_state(["KhQh", hand], "Ac7s5h")
            for card, size in (("2c", 400), ("2d", 1200)):
                state.check_or_call()
                state.complete_bet_or_raise_to(size)
                state.check_or_call()
                state.deal_board(card)
            if bet:
                state.complete_bet_or_raise_to(state.total_pot_amount)
            else:
                state.check_or_call()
            return decide(LAG, state, seed)[0]
        self.assertEqual({river("7d5d", False, seed) for seed in range(30)}, {"CheckingOrCalling"})
        self.assertEqual({river("7d5d", True, seed) for seed in range(30)}, {"Folding"})
        self.assertEqual({river("Ad7d", False, seed) for seed in range(30)}, {"CompletionBettingOrRaisingTo"})

    def test_no_one_pair_raise_against_river_lead(self):
        # 레이저(버튼)가 탑페어 AK로 플랍·턴에 벳·콜을 받았고, 리버에서 BB가 먼저 벳했다: 원페어로는 레이즈하지 않는다.
        # 플랍에서 리드를 받으면 탑페어로 가끔 레이즈한다
        def facing_lead(street_cards):
            moves = set()
            for seed in range(40):
                state = flop_state(["3s4s", "AdKd"], "Kc7s2h")
                for card in street_cards:
                    state.check_or_call()
                    state.complete_bet_or_raise_to(400)
                    state.check_or_call()
                    state.deal_board(card)
                state.complete_bet_or_raise_to(state.total_pot_amount // 2)
                moves.add(decide(LAG, state, seed)[0])
            return moves
        self.assertNotIn("CompletionBettingOrRaisingTo", facing_lead(("5d", "9c")))
        self.assertIn("CompletionBettingOrRaisingTo", facing_lead(()))

    def test_small_bet_on_paired_flop(self):
        # 페어 플랍(7♥7♣2♥)은 무늬가 둘이어도 1/3 팟으로 C벳한다
        for seed in range(30):
            state = flop_state(["3s4s", "AdAs"], "7h7c2h")
            state.check_or_call()
            pot = state.total_pot_amount
            kind, amount = decide(TAG, state, seed)
            if kind == "CompletionBettingOrRaisingTo":
                break
        self.assertAlmostEqual(amount, pot / 3, delta=100)

    def ip_flop(self, style, seed, board="Kc7s2h"):
        state = flop_state(["3s4s", "AdKd"], board)
        state.check_or_call()  # BB 체크 → 프리플랍 레이저(버튼)의 차례
        return decide(style, state, seed)[0]

    def test_traps_top_pair_on_dry_flop_sometimes(self):
        moves = {self.ip_flop(TAG, seed) for seed in range(40)}
        self.assertEqual(moves, {"CompletionBettingOrRaisingTo", "CheckingOrCalling"})
        # 숙련되지 않은 성향(피쉬)은 늘 같은 기준으로 친다
        self.assertEqual({self.ip_flop(FISH, seed) for seed in range(40)}, {"CompletionBettingOrRaisingTo"})

    def test_checks_to_the_aggressor(self):
        # BB(0번, 프리플랍 콜러)는 탑페어여도 레이저에게 체크하고 벳이 오면 콜한다. 셋은 체크레이즈한다
        for hand, answer in (("AdKd", "CheckingOrCalling"), ("KdKh", "CompletionBettingOrRaisingTo")):
            moves = {decide(TAG, flop_state([hand, "3s4s"], "Kc7s2h"), seed)[0] for seed in range(20)}
            self.assertEqual(moves, {"CheckingOrCalling"})
            state = flop_state([hand, "3s4s"], "Kc7s2h")
            state.check_or_call()
            state.complete_bet_or_raise_to(400)
            self.assertEqual(decide(TAG, state)[0], answer)
        # 레이저가 플랍을 체크로 넘겼으면 턴에 먼저 벳(프로브)한다
        def turn():
            state = flop_state(["AdKd", "3s4s"], "Kc7s2h")
            state.check_or_call()
            state.check_or_call()
            state.deal_board("5d")
            return state
        self.assertIn("CompletionBettingOrRaisingTo", {decide(TAG, turn(), seed)[0] for seed in range(20)})
        # 동크 벳 습관(피쉬 + 동크 베터)은 그대로다
        self.assertIn("CompletionBettingOrRaisingTo",
                      {decide(DONK_BETTOR, flop_state(["AdKd", "3s4s"], "Kc7s2h"), seed)[0] for seed in range(20)})

    def test_bluffs_less_multiway(self):
        # 프리플랍 레이저가 에어로 C벳하는 빈도: 헤즈업보다 3인 팟에서 적다
        def cbets(holes):
            count = 0
            for seed in range(200):
                state = flop_state(holes, "Kc7s2h")
                while state.actor_index != len(holes) - 1:
                    state.check_or_call()
                count += decide(BALANCED_REG, state, seed)[0] == "CompletionBettingOrRaisingTo"
            return count
        self.assertLess(cbets(["3s4s", "5d6d", "QhJh"]), 0.7 * cbets(["3s4s", "QhJh"]))

    def test_barrels_scare_turn_after_betting_flop(self):
        moves = set()
        for seed in range(40):
            state = flop_state(["8d7c", "3s4s"], "Jc9s2h")
            bot = StyleBot(BALANCED_REG, random.Random(seed))
            bot._bet_streets = {1}  # 플랍에 베팅했다
            state.check_or_call()
            state.check_or_call()
            state.deal_board("As")  # 겁나는 턴: 오버카드 A
            before = len(state.operations)
            bot._now = BALANCED_REG
            bot._postflop(state)
            moves.add(type(state.operations[before]).__name__)
        self.assertIn("CompletionBettingOrRaisingTo", moves)


class ShortJamTest(unittest.TestCase):
    """6인 100/200, 각자 3,200(16BB). 앞 4명이 폴드하고 SB(0번)·BB(1번)만 남는다."""

    def blinds(self, sb_hand, bb_hand, actions):
        state = NoLimitTexasHoldem(AUTOMATIONS, False, 0, (100, 200), 200, divmod=chip_divmod)([3200] * 6, 6)
        for hole in [sb_hand, bb_hand, "2c3d", "4h5s", "7c2d", "8d3h"]:
            state.deal_hole(hole)
        for _ in range(4):
            state.fold()
        for action in actions:
            state.check_or_call() if action == "c" else state.complete_bet_or_raise_to(int(action))
        return state

    def move(self, style, state, seed=0):
        ops = len(state.operations)
        StyleBot(style, random.Random(seed)).act(state)
        return type(state.operations[ops]).__name__

    def test_calls_reshove_after_open_by_pot_odds(self):
        # SB가 2BB 오픈, BB 올인: AT·77은 콜(예전엔 QQ+·AK만), 96s는 폴드
        self.assertEqual(self.move(TAG, self.blinds("AhTc", "KcJs", ["400", "3200"])), "CheckingOrCalling")
        self.assertEqual(self.move(TAG, self.blinds("7s7d", "KcJs", ["400", "3200"])), "CheckingOrCalling")
        self.assertEqual(self.move(TAG, self.blinds("9s6s", "KcJs", ["400", "3200"])), "Folding")

    def test_open_shove_is_called_by_pot_odds(self):
        # SB가 바로 올인: BB는 오픈 레인지가 아니라 올인 레인지 상대 에퀴티로 받는다(예전엔 96s도 콜했다)
        self.assertEqual(self.move(TAG, self.blinds("2s2d", "AhTc", ["3200"])), "CheckingOrCalling")
        self.assertEqual(self.move(TAG, self.blinds("2s2d", "9s6s", ["3200"])), "Folding")

    def test_sb_limp_shove(self):
        # 숙련된 SB는 림프 셔브 레인지로 가끔 림프하고, BB의 아이솔레이션 레이즈에 올인한다
        moves = {self.move(BALANCED_REG, self.blinds("Ah5c", "KcJs", []), seed) for seed in range(30)}
        self.assertIn("CheckingOrCalling", moves)
        state = self.blinds("Ah5c", "KcJs", ["c", "600"])
        self.move(BALANCED_REG, state)
        self.assertEqual(state.stacks[0], 0)
        # 림프 셔브 레인지 밖(T4o)은 림프한 뒤 아이솔레이션에 올인하지 않는다
        state = self.blinds("Th4c", "KcJs", ["c", "600"])
        self.move(BALANCED_REG, state)
        self.assertGreater(state.stacks[0], 0)


class FourBetShoveTest(unittest.TestCase):
    def four_bet(self, chips):
        # 6인: 3번(봇, KK)이 440 오픈, 4번이 1,320 3벳, 나머지 폴드 → 봇의 4벳 크기
        state = NoLimitTexasHoldem(AUTOMATIONS, False, 0, (100, 200), 200, divmod=chip_divmod)([chips] * 6, 6)
        for hole in ["2c3d", "4h5s", "7c2d", "KsKd", "Qc3h", "8d3h"]:
            state.deal_hole(hole)
        for action in ["f", "440", "1320", "f", "f", "f"]:
            state.fold() if action == "f" else state.complete_bet_or_raise_to(int(action))
        StyleBot(TAG, random.Random(0)).act(state)
        return state.bets[3]

    def test_shoves_when_four_bet_commits_the_stack(self):
        self.assertEqual(self.four_bet(5000), 5000)  # 25BB: 2.2배(2,904)가 스택의 40%를 넘어 올인
        self.assertAlmostEqual(self.four_bet(20000), 2904, delta=100)  # 100BB: 2.2배


class PostflopResponseTest(unittest.TestCase):
    """헤즈업 flop_state에서 1번(버튼)이 프리플랍 레이저, 0번(BB)이 플랍에서 먼저 행동한다."""

    def decisions(self, style, holes, actions, seeds=200):
        counts = {}
        for seed in range(seeds):
            state = flop_state(holes, "Ks9c4d")
            for action in actions:
                state.check_or_call() if action == "c" else state.complete_bet_or_raise_to(int(action[2:]))
            ops = len(state.operations)
            StyleBot(style, random.Random(seed)).act(state)
            name = type(state.operations[ops]).__name__
            counts[name] = counts.get(name, 0) + 1
        return counts

    def test_cbet_frequency_follows_style(self):
        tag = self.decisions(TAG, ["7h2c", "AhQd"], ["c"]).get("CompletionBettingOrRaisingTo", 0)
        nit = self.decisions(NIT, ["7h2c", "AhQd"], ["c"]).get("CompletionBettingOrRaisingTo", 0)
        self.assertGreater(tag, nit + 40)  # 0.6 대 0.3, 아무것도 없는 A하이

    def test_facing_cbet(self):
        # BB가 체크하고 레이저가 C벳 600. 7-2로 피트 오어 폴드는 늘 접고 콜링 스테이션은 자주 따라간다.
        self.assertEqual(self.decisions(FIT_OR_FOLD, ["7h2c", "AhQd"], ["c", "b 600"]), {"Folding": 200})
        self.assertGreater(self.decisions(STATION, ["7h2c", "AhQd"], ["c", "b 600"]).get("CheckingOrCalling", 0), 100)

    def test_facing_check_raise(self):
        # 레이저가 탑 페어로 C벳했다가 체크레이즈를 받는다. 유리대포는 접고 콜링 스테이션은 따라간다.
        actions = ["c", "b 600", "b 1800"]
        self.assertEqual(self.decisions(GLASS_CANNON, ["7h2c", "AsKd"], actions), {"Folding": 200})
        self.assertEqual(self.decisions(STATION, ["7h2c", "AsKd"], actions), {"CheckingOrCalling": 200})

    def test_facing_donk_bet(self):
        # 레이저가 탑 페어로 동크 베팅을 받는다. LAG는 자주 레이즈하고 콜링 스테이션은 콜만 한다.
        lag = self.decisions(LAG, ["7h2c", "AsKd"], ["b 400"])
        self.assertGreater(lag.get("CompletionBettingOrRaisingTo", 0), 60)
        self.assertEqual(self.decisions(STATION, ["7h2c", "AsKd"], ["b 400"]), {"CheckingOrCalling": 200})


class ReviewRegressionTest(unittest.TestCase):
    def test_calls_short_all_in_raise_with_top_pair(self):
        # TAG(레이즈를 받으면 투 페어 이상만 따라감)가 탑 페어로 200을 베팅했는데 상대가 250으로 짧게 올인했다.
        # 팟 1,650에 50만 더 내면 되므로 따라간다.
        state = flop_state(["7h2c", "AsKd"], "Ks9c4d", stacks=[850, 20000])
        state.check_or_call()
        state.complete_bet_or_raise_to(200)
        state.complete_bet_or_raise_to(250)
        StyleBot(TAG, random.Random(0)).act(state)
        self.assertTrue(state.statuses[1])

    def test_check_raise_only_once(self):
        # 체크레이즈한 뒤 다시 레이즈를 받으면 원페어로는 리레이즈하지 않는다(팟 오즈도 나빠 접는다).
        state = flop_state(["AsKd", "7h2c"], "Ks9c4d")
        bot = StyleBot(CHECK_RAISER, random.Random(0))
        bot._check_raise = (id(state), 1)
        state.check_or_call()
        state.complete_bet_or_raise_to(600)
        state.complete_bet_or_raise_to(1800)  # 0번 체크레이즈
        state.complete_bet_or_raise_to(5400)
        ops = len(state.operations)
        bot.act(state)
        self.assertEqual(type(state.operations[ops]).__name__, "Folding")

    def test_raise_after_donk_is_not_a_donk(self):
        # 0번이 동크 베팅하고 1번이 레이즈했다. 레이저(2번) LAG는 탑 페어로 다시 레이즈하지 않는다.
        for seed in range(100):
            state = flop_state(["7h2c", "8h8c", "AsKd"], "Ks9c4d")
            state.complete_bet_or_raise_to(400)
            state.complete_bet_or_raise_to(1200)
            ops = len(state.operations)
            StyleBot(LAG, random.Random(seed)).act(state)
            self.assertEqual(type(state.operations[ops]).__name__, "CheckingOrCalling", seed)


def _quiet_state():
    """틸터가 행동하지 않은 판(손실 판정 없음)."""
    game = NoLimitTexasHoldem(AUTOMATIONS, False, 0, (100, 200), 200, divmod=chip_divmod)
    return game([20000, 20000], 2)


if __name__ == "__main__":
    unittest.main()


class OpponentReadTest(unittest.TestCase):
    """숙련된 봇이 상대의 포스트플랍 폴드율을 관찰해 과폴드·콜링 스테이션으로 태그하고 헤즈업에서 노린다."""

    def test_counts_folds_to_postflop_bets(self):
        # BB가 체크, 버튼 벳, BB 폴드 → BB는 벳을 한 번 받고 접었다. 버튼은 받은 벳이 없다
        state = flop_state(["7h2c", "AsKd"], "Ks9c4d")
        state.check_or_call()
        state.complete_bet_or_raise_to(400)
        state.fold()
        self.assertEqual(styles.faced_bets(state), [(0, True)])
        bot = StyleBot(TAG, random.Random(0))
        bot.hand_start(["bb", "btn"], state)
        bot.hand_over(state)
        self.assertEqual(bot.reads, {"bb": [1, 1]})

    def test_tags_need_samples(self):
        bot = StyleBot(TAG, random.Random(0))
        bot.reads = {"few": [5, 5], "folder": [20, 16], "station": [20, 2], "normal": [20, 9]}
        self.assertEqual([bot.tag(n) for n in ("few", "folder", "station", "normal", "unseen")],
                         [None, styles.TAG_OVERFOLD, styles.TAG_STATION, None, None])

    def bot_on_turn(self, style, hand, read, seed):
        # 레이저(버튼, 1번)가 플랍 C벳·콜을 받고 턴에 체크를 받았다. 상대(BB)에 대한 관찰은 read
        state = flop_state(["QhJh", hand], "Kc7s2h")
        state.check_or_call()
        state.complete_bet_or_raise_to(400)
        state.check_or_call()
        state.deal_board("4d")
        state.check_or_call()
        bot = StyleBot(style, random.Random(seed))
        bot.hand_start(["bb", "btn"], state)
        bot.reads = {"bb": read}
        before = len(state.operations)
        bot.act(state)
        return type(state.operations[before]).__name__

    def bets(self, style, hand, read):
        return sum(self.bot_on_turn(style, hand, read, seed) == "CompletionBettingOrRaisingTo" for seed in range(100))

    def test_bluffs_overfolder_more(self):
        # 에어(63s, K72-4 보드에서 페어도 드로우도 아님)로 턴 벳: 과폴드에게 훨씬 자주, 숙련되지 않은 성향(피쉬)은 그대로
        normal, folder = [20, 9], [20, 16]
        self.assertGreater(self.bets(BALANCED_REG, "6s3s", folder), self.bets(BALANCED_REG, "6s3s", normal) + 25)
        self.assertEqual(self.bets(FISH, "6s3s", folder), self.bets(FISH, "6s3s", normal))

    def test_value_bets_thin_and_stops_bluffing_against_station(self):
        # 세컨드 페어(7)는 보통 턴에 체크하지만 콜링 스테이션에게는 밸류 벳한다. 에어 블러프는 줄인다
        normal, station = [20, 9], [20, 2]
        self.assertEqual(self.bets(BALANCED_REG, "7d6d", normal), 0)
        self.assertEqual(self.bets(BALANCED_REG, "7d6d", station), 100)
        self.assertLess(self.bets(BALANCED_REG, "6s3s", station), self.bets(BALANCED_REG, "6s3s", normal))


class OpponentReadStage2Test(unittest.TestCase):
    """2단계 관찰: 프리플랍 참여율(타이트), 체크레이즈, 쇼다운에 공개된 리버 벳(블러퍼·정직·폴라 사이즈)."""

    def test_hand_notes(self):
        # BB(0번)가 플랍 체크레이즈, 리버에 팟 크기 벳(오버벳)으로 에어(72)를 쇼다운했다
        state = flop_state(["7h2c", "AsKd"], "Ks9c4d")
        state.check_or_call()
        state.complete_bet_or_raise_to(400)
        state.complete_bet_or_raise_to(1200)
        state.check_or_call()
        for card in ("5d", "6h"):
            state.deal_board(card)
            if card == "5d":
                state.check_or_call()
                state.check_or_call()
        state.complete_bet_or_raise_to(state.total_pot_amount)
        state.check_or_call()
        notes = styles.hand_notes(state)
        self.assertEqual((notes["vpip"], notes["check_raise"], notes["river_bets"]), ({0, 1}, [(0, True)], {0: True}))
        self.assertEqual(notes["shown"][0], ["7h", "2c"])
        bot = StyleBot(TAG, random.Random(0))
        bot.hand_start(["bb", "btn"], state)
        bot.hand_over(state)
        note = bot.notes["bb"]
        self.assertEqual((note["cr"], note["river_shown"], note["river_air"], note["big_air"]), (1, 1, 1, 1))

    def test_tags_from_notes(self):
        from collections import Counter
        bot = StyleBot(TAG, random.Random(0))
        bot.notes = {
            "nit": Counter(hands=30, vpip=3), "loose": Counter(hands=30, vpip=12),
            "cr": Counter(cr_chances=6, cr=2), "bluffer": Counter(river_shown=2, river_air=1),
            "honest": Counter(river_shown=3), "polar": Counter(big_shown=2, big_air=1, big_value=1),
        }
        self.assertEqual({n: bot.tags(n) for n in bot.notes}, {
            "nit": {styles.TAG_TIGHT}, "loose": set(), "cr": {styles.TAG_CHECK_RAISER}, "bluffer": {styles.TAG_BLUFFER},
            "honest": {styles.TAG_HONEST}, "polar": {styles.TAG_POLAR}})

    def preflop_bot(self, holes, actions, notes):
        return self.preflop_move(holes, actions, notes)[0]

    def preflop_move(self, holes, actions, notes):
        """9인 100/200에서 actions('f' 폴드, 'c' 콜, 숫자 레이즈)대로 진행한 뒤 다음 자리의 TAG 봇이 행동한다. (행동 이름, 금액)."""
        from collections import Counter
        state = NoLimitTexasHoldem(AUTOMATIONS, False, 0, (100, 200), 200, divmod=chip_divmod)([20000] * 9, 9)
        for hole in holes:
            state.deal_hole(hole)
        for action in actions:
            state.fold() if action == "f" else state.check_or_call() if action == "c" else state.complete_bet_or_raise_to(int(action))
        bot = StyleBot(TAG, random.Random(0))
        bot.hand_start([f"p{i}" for i in range(9)], state)
        bot.notes = {name: Counter(note) for name, note in notes.items()}
        before = len(state.operations)
        bot.act(state)
        op = state.operations[before]
        return type(op).__name__, getattr(op, "amount", None)

    # 3벳 크기: UTG(p2)가 500으로 오픈하고 버튼(p8)이 3벳한다. 표준 3벳은 1,500(3배)이다
    THREE_BET_HOLES = ["2c3d", "4h5s", "{}", "Qc3h", "Jd4c", "Th2s", "9c3s", "6d2h", "{}"]

    def three_bet_spot(self, opener, button, three_bet, notes=None):
        holes = [h.format(opener if i == 2 else button) for i, h in enumerate(self.THREE_BET_HOLES)]
        return self.preflop_move(holes, ["500"] + ["f"] * 5 + [str(three_bet), "f", "f"], notes or {})

    def test_three_bet_price_narrows_calls(self):
        # 오프너의 JTs는 3배 3벳에는 콜하지만 5배 3벳에는 접는다(콜 가격이 비싸다). JJ는 5배에도 콜한다
        self.assertEqual(self.three_bet_spot("JhTh", "7s7h", 1500)[0], "CheckingOrCalling")
        self.assertEqual(self.three_bet_spot("JhTh", "7s7h", 2500)[0], "Folding")
        self.assertEqual(self.three_bet_spot("JhJs", "7s7h", 2500)[0], "CheckingOrCalling")

    def test_reads_big_three_bet_sizing(self):
        # 1.5배 큰 3벳(2,250): 보통은 KQs로 콜하고 JTs는 접는다. 큰 3벳이 늘 밸류였던 상대에게는 KQs도 접고,
        # 큰 3벳으로 블러프를 보여준 상대에게는 가격으로 좁히지 않아 JTs로도 콜한다
        value = {"p8": {"3b_big_shown": 2, "3b_big_value": 2}}
        bluff = {"p8": {"3b_big_shown": 1, "3b_big_value": 0}}
        self.assertEqual(self.three_bet_spot("KhQh", "7s7h", 2250)[0], "CheckingOrCalling")
        self.assertEqual(self.three_bet_spot("JhTh", "7s7h", 2250)[0], "Folding")
        self.assertEqual(self.three_bet_spot("KhQh", "7s7h", 2250, value)[0], "Folding")
        self.assertEqual(self.three_bet_spot("JhTh", "7s7h", 2250, bluff)[0], "CheckingOrCalling")

    def test_bluff_four_bet_when_three_bettor_folds(self):
        # 오프너의 QJs: 보통은 3벳에 콜. 3벳한 사람이 4벳에 자주 접었으면(기대값 > 0) 4벳 블러프한다
        self.assertEqual(self.three_bet_spot("QhJh", "7s7h", 1500)[0], "CheckingOrCalling")
        folds = {"p8": {"4b_faced": 4, "4b_fold": 4}}
        self.assertEqual(self.three_bet_spot("QhJh", "7s7h", 1500, folds)[0], "CompletionBettingOrRaisingTo")
        calls = {"p8": {"4b_faced": 4, "4b_fold": 0}}
        self.assertEqual(self.three_bet_spot("QhJh", "7s7h", 1500, calls)[0], "CheckingOrCalling")

    def test_three_bet_size_exploits_opener(self):
        # 버튼(p8)이 UTG 오픈에 3벳: 보통 3배(1,500). 큰 3벳에 자주 접는 오프너에게는 QQ·KQs 모두 4.5배(2,250이 칩 단위로 2,200),
        # 큰 3벳에도 따라오는 오프너에게는 밸류(QQ)만 크게 친다
        folder = {"p2": {"3b_big": 4, "3b_big_fold": 4}}
        caller = {"p2": {"3b_big": 4, "3b_big_fold": 0}}
        spot = ["500"] + ["f"] * 5

        def size(hand, notes):
            holes = [h.format("7s7h" if i == 2 else hand) for i, h in enumerate(self.THREE_BET_HOLES)]
            return self.preflop_move(holes, spot, notes)[1]
        self.assertEqual((size("QhQs", {}), size("KhQh", {})), (1500, 1500))
        self.assertEqual((size("QhQs", folder), size("KhQh", folder)), (2200, 2200))
        self.assertEqual((size("QhQs", caller), size("KhQh", caller)), (2200, 1500))

    def test_three_bet_notes(self):
        # UTG(p2) 오픈 500, 버튼(p8) 올인 3벳(큰 3벳), UTG 콜, 쇼다운에 버튼의 AKs 공개 → 큰 3벳을 받고 콜, 큰 3벳 밸류 공개.
        # 같은 3벳에 UTG가 4벳하고 버튼이 접으면 → 큰 3벳에 폴드 아님, 4벳에 폴드
        def play(actions):
            state = NoLimitTexasHoldem(AUTOMATIONS, False, 0, (100, 200), 200, divmod=chip_divmod)([20000] * 9, 9)
            for hole in ["2c3d", "4h5s", "7s7h", "Qc3h", "Jd4c", "Th2s", "9c3s", "6d2h", "AhKh"]:
                state.deal_hole(hole)
            for action in actions:
                state.fold() if action == "f" else state.check_or_call() if action == "c" else state.complete_bet_or_raise_to(int(action))
            while state.can_deal_board():
                state.deal_board({0: "2s8d9d", 3: "Jc", 4: "Qd"}[len(list(state.get_board_cards(0)))])
            return state
        shown = play(["500"] + ["f"] * 5 + ["20000", "f", "f", "c"])
        notes = styles.hand_notes(shown)
        self.assertEqual((notes["vs_big_3bet"], notes["big_3bet_shown"], notes["vs_4bet"]), ([(2, False)], [(8, True)], []))
        bot = StyleBot(TAG, random.Random(0))
        bot.hand_start([f"p{i}" for i in range(9)], shown)
        bot.hand_over(shown)
        self.assertEqual((bot.notes["p2"]["3b_big"], bot.notes["p8"]["3b_big_value"]), (1, 1))
        four = play(["500"] + ["f"] * 5 + ["2250", "f", "f", "5000", "f"])
        notes = styles.hand_notes(four)
        self.assertEqual((notes["vs_big_3bet"], notes["vs_4bet"]), ([(2, False)], [(8, True)]))

    def test_steals_wider_against_tight_blinds(self):
        # 버튼(8번) TAG의 87o는 오픈 레인지 밖이지만 두 블라인드가 모두 타이트하면 스틸한다
        holes = ["2c3d", "4h5s", "Ks2d", "Qc3h", "Jd4c", "Th2s", "9c3s", "6d2h", "8h7c"]
        tight = {"hands": 30, "vpip": 3}
        self.assertEqual(self.preflop_bot(holes, ["f"] * 6, {}), "Folding")
        self.assertEqual(self.preflop_bot(holes, ["f"] * 6, {"p0": tight, "p1": tight}), "CompletionBettingOrRaisingTo")
        self.assertEqual(self.preflop_bot(holes, ["f"] * 6, {"p0": tight}), "Folding")  # BB는 타이트하지 않다

    def test_respects_tight_three_bet(self):
        # 버튼이 44로 오픈하고 BB가 3벳: 보통은 콜, 타이트한 BB의 3벳이면 접는다
        holes = ["2c3d", "Ks2d", "Qc3h", "Jd4c", "Th2s", "9c3s", "6d2h", "8h7c", "4h4s"]
        actions = ["f"] * 6 + ["600", "f", "1800"]
        self.assertEqual(self.preflop_bot(holes, actions, {}), "CheckingOrCalling")
        self.assertEqual(self.preflop_bot(holes, actions, {"p1": {"hands": 30, "vpip": 3}}), "Folding")

    def river_bot(self, hand, bet_share, note, style=TAG):
        # BB(0번)인 봇이 체크로 리버까지 가서 체크, 버튼이 팟의 bet_share배를 벳했다. 버튼에 대한 관찰은 note
        from collections import Counter
        state = flop_state([hand, "3s4s"], "Kc7s2h")
        for card in ("Td", "Jh"):
            state.check_or_call()
            state.check_or_call()
            state.deal_board(card)
        state.check_or_call()
        state.complete_bet_or_raise_to(int(state.total_pot_amount * bet_share))
        bot = StyleBot(style, random.Random(0))
        bot.hand_start(["bb", "btn"], state)
        bot.notes = {"btn": Counter(note)}
        before = len(state.operations)
        bot.act(state)
        return type(state.operations[before]).__name__

    def test_river_reads(self):
        # 세컨드 페어(7)는 큰 리버 벳에 접지만 블러퍼에게는 받고, 폴라 사이즈의 오버벳도 받는다
        self.assertEqual(self.river_bot("7d6c", 1.0, {}), "Folding")
        self.assertEqual(self.river_bot("7d6c", 1.0, {"river_shown": 2, "river_air": 1}), "CheckingOrCalling")
        self.assertEqual(self.river_bot("7d6c", 1.5, {"big_shown": 2, "big_air": 1, "big_value": 1}), "CheckingOrCalling")
        # 탑페어(K)는 큰 리버 벳에 콜하지만 정직한 상대의 벳에는 접는다
        self.assertEqual(self.river_bot("Kd8c", 1.0, {}), "CheckingOrCalling")
        self.assertEqual(self.river_bot("Kd8c", 1.0, {"river_shown": 3}), "Folding")

    def test_respects_check_raiser(self):
        # 레이저(버튼)가 탑페어로 C벳하고 BB의 체크레이즈를 받았다: 보통은 콜, 체크레이즈 많은 상대면 접는다
        from collections import Counter
        def respond(note):
            state = flop_state(["3s4s", "AdKd"], "Kc7s2h")
            state.check_or_call()
            state.complete_bet_or_raise_to(400)
            state.complete_bet_or_raise_to(1200)
            bot = StyleBot(TAG, random.Random(0))
            bot.hand_start(["bb", "btn"], state)
            bot.notes = {"bb": Counter(note)}
            before = len(state.operations)
            bot.act(state)
            return type(state.operations[before]).__name__
        self.assertEqual(respond({}), "CheckingOrCalling")
        self.assertEqual(respond({"cr_chances": 4, "cr": 2}), "Folding")


class FourBetJamTest(unittest.TestCase):
    def respond(self, hand, chips):
        # HJ(6번)가 오픈, CO(7번) 봇이 3벳, HJ가 4벳 올인. 봇은 hand를 들고 있다
        state = NoLimitTexasHoldem(AUTOMATIONS, False, 0, (100, 200), 200, divmod=chip_divmod)([chips] * 9, 9)
        for hole in ["2c3d", "4h5s", "Ks2d", "Qc3h", "Jd4c", "Th2s", "9c3s", hand, "6d2h"]:
            state.deal_hole(hole)
        for action in ["f", "f", "f", "f", "600", "1800", "f", "f", "f", str(chips)]:
            state.fold() if action == "f" else state.complete_bet_or_raise_to(int(action))
        bot = StyleBot(TAG, random.Random(0))
        before = len(state.operations)
        bot.act(state)
        return type(state.operations[before]).__name__

    def test_calls_deep_jam_only_with_premiums(self):
        self.assertEqual(self.respond("JsJh", 20000), "Folding")  # 100BB 올인은 JJ로 받지 않는다
        self.assertEqual(self.respond("AhQh", 20000), "Folding")
        self.assertEqual(self.respond("QsQh", 20000), "CheckingOrCalling")
        self.assertEqual(self.respond("JsJh", 6000), "CheckingOrCalling")  # 30BB면 그대로 콜
