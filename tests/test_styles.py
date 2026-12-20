import random
import unittest
import warnings

from pokerkit import NoLimitTexasHoldem

from bots.styles import (CHECK_RAISER, DONK_BETTOR, MANIAC, MIN_RAISER, SHORT_STACKER, TAG, TILTER, BUBBLE_NIT,
                         TILT_HANDS, StyleBot, draw_outs, made_strength)
from simulations.cash import run_cash
from simulations.hand import AUTOMATIONS, chip_divmod
from simulations.tournament import load_structure

# 정해 둔 카드를 돌리면 자동으로 태운 카드와 겹친다는 경고가 나온다. 판정에는 영향이 없다.
warnings.filterwarnings("ignore", "A card being dealt")


def flop_state(holes, board):
    """각자 20,000으로 시작해 프리플랍 첫 행동자가 600으로 레이즈하고 모두 콜한 뒤 board가 깔린 상태.

    헤즈업이면 0번이 BB이고 플랍에서 먼저 행동한다. 3인이면 2번(버튼)이 레이저, 0번(SB)이 플랍 첫 행동자다.
    """
    game = NoLimitTexasHoldem(AUTOMATIONS, False, 0, (100, 200), 200, divmod=chip_divmod)
    state = game([20000] * len(holes), len(holes))
    for hole in holes:
        state.deal_hole(hole)
    state.complete_bet_or_raise_to(600)
    while state.actor_index is not None and state.street_index == 0:
        state.check_or_call()
    state.deal_board(board)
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
    def test_draw_folds_to_pot_sized_bet(self):
        # 다음 한 장 18%로는 팟 크기 베팅(필요 승률 약 33%)에 콜하지 않는다.
        state = flop_state(["As3s", "8h8c"], "Qs7s2d")
        state.check_or_call()
        state.complete_bet_or_raise_to(1200)
        StyleBot(TAG, random.Random(0)).act(state)
        self.assertFalse(state.statuses[0])

    def test_check_raise_intent_ends_with_hand(self):
        bot = StyleBot(CHECK_RAISER, random.Random(0))
        bot._check_raise = (123, 1)
        bot.hand_over(_quiet_state())
        self.assertIsNone(bot._check_raise)

    def test_draws_call_with_pot_odds(self):
        # 하이카드에 플러시 드로우(다음 한 장 9아웃 ≈ 18%). 팟 1,200에 300 베팅이면 콜에 필요한 승률은 약 17%다.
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
        def open_with_kq():
            game = NoLimitTexasHoldem(AUTOMATIONS, False, 0, (100, 200), 200, divmod=chip_divmod)
            state = game([20000] * 3, 3)
            for hole in ("2c3d", "4h5h", "KsQd"):
                state.deal_hole(hole)
            bot.act(state)
            return state.bets[2]
        self.assertEqual(open_with_kq(), 600)
        bot.bubble(True)
        self.assertEqual(open_with_kq(), 0)

    def test_short_stacker_buys_quarter(self):
        structure = load_structure("simulations/structures/cash-9max.toml")
        rng = random.Random(0)
        bots = {"숏": StyleBot(SHORT_STACKER, rng), "탁": StyleBot(TAG, rng)}
        self.assertEqual(bots["숏"].buy_in_amount(structure["buy_in"]), structure["buy_in"] // 4)
        net = run_cash(structure, bots, 50, rng)
        self.assertEqual(sum(net.values()), 0)


def _quiet_state():
    """틸터가 행동하지 않은 판(손실 판정 없음)."""
    game = NoLimitTexasHoldem(AUTOMATIONS, False, 0, (100, 200), 200, divmod=chip_divmod)
    return game([20000, 20000], 2)


if __name__ == "__main__":
    unittest.main()
