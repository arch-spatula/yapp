"""성향별 규칙 기반 봇: TAG, LAG, 콜링 스테이션, 닛.

프리플랍은 Chen 공식 점수로, 포스트플랍은 완성된 족보 등급으로 판단한다.
"""

import math
import random
from dataclasses import dataclass

from pokerkit import Label, State

from simulations.hand import CHIP_UNIT

RANK_ORDER = "23456789TJQKA"
CHEN_HIGH = {"A": 10, "K": 8, "Q": 7, "J": 6, "T": 5}
LABEL_ORDER = list(Label)  # HIGH_CARD(0) ... STRAIGHT_FLUSH(8)


def chen_score(cards) -> float:
    """Bill Chen의 프리플랍 핸드 점수(대략 -1 ~ 20, 0.5는 올림)."""
    (r1, s1), (r2, s2) = sorted(
        ((repr(c)[0], repr(c)[1]) for c in cards),
        key=lambda rs: RANK_ORDER.index(rs[0]),
        reverse=True,
    )
    high = CHEN_HIGH.get(r1, RANK_ORDER.index(r1) / 2 + 1)
    if r1 == r2:
        return max(high * 2, 5)

    score = high + (2 if s1 == s2 else 0)
    gap = RANK_ORDER.index(r1) - RANK_ORDER.index(r2) - 1
    score -= {0: 0, 1: 1, 2: 2, 3: 4}.get(gap, 5)
    if gap <= 1 and RANK_ORDER.index(r1) < RANK_ORDER.index("Q"):
        score += 1
    return math.ceil(score)


def made_strength(state: State, player: int) -> int:
    """보드만으로 만든 페어는 빼고 센 족보 등급(0=하이카드 ~ 8=스트레이트 플러시)."""
    strength = LABEL_ORDER.index(state.get_hand(player, 0, 0).entry.label)
    board = [repr(c)[0] for c in state.get_board_cards(0)]
    board_paired = len(set(board)) < len(board)
    if board_paired and strength in (1, 2):
        strength -= 1
    return strength


@dataclass(frozen=True)
class Style:
    name: str
    open_score: float  # 아무도 레이즈하지 않았을 때 레이즈할 최소 점수
    call_score: float  # 콜(림프 포함)할 최소 점수
    reraise_score: float  # 레이즈에 다시 레이즈할 최소 점수
    push_score: float  # 12BB 이하일 때 올인할 최소 점수
    bet_strength: int  # 포스트플랍 밸류 베팅 최소 족보 등급
    call_strength: int  # 포스트플랍 콜 최소 족보 등급
    bluff: float  # 체크로 넘어왔을 때 블러프 베팅 확률
    call_down: float  # 약한 패로도 콜할 확률


TAG = Style("TAG", 8, 9, 11, 7, 1, 1, 0.15, 0.0)
LAG = Style("LAG", 5, 6, 9, 5, 1, 1, 0.35, 0.1)
STATION = Style("STATION", 12, 2, 15, 6, 2, 1, 0.02, 0.6)
NIT = Style("NIT", 10, 12, 14, 10, 2, 2, 0.03, 0.0)
STYLES = (TAG, LAG, STATION, NIT)


class StyleBot:
    def __init__(self, style: Style, rng: random.Random):
        self.style = style
        self.rng = rng

    def act(self, state: State) -> None:
        if state.street_index == 0:
            self._preflop(state)
        else:
            self._postflop(state)

    def _raise_to(self, state: State, amount: int) -> None:
        if not state.can_complete_bet_or_raise_to():
            state.check_or_call()
            return
        low = state.min_completion_betting_or_raising_to_amount
        high = state.max_completion_betting_or_raising_to_amount
        amount = round(amount / CHIP_UNIT) * CHIP_UNIT
        state.complete_bet_or_raise_to(min(max(amount, low), high))

    def _fold_or_check(self, state: State) -> None:
        if state.can_fold():
            state.fold()
        else:
            state.check_or_call()

    def _preflop(self, state: State) -> None:
        s = self.style
        player = state.actor_index
        bb = max(state.blinds_or_straddles)
        score = chen_score(state.hole_cards[player])
        top_bet = max(state.bets)

        if state.stacks[player] + state.bets[player] <= 12 * bb:
            if score >= s.push_score:
                self._raise_to(state, state.stacks[player] + state.bets[player])
            else:
                self._fold_or_check(state)
        elif top_bet <= bb:
            if score >= s.open_score:
                self._raise_to(state, 3 * bb)
            elif score >= s.call_score:
                state.check_or_call()
            else:
                self._fold_or_check(state)
        elif score >= s.reraise_score:
            self._raise_to(state, 3 * top_bet)
        elif score >= s.call_score:
            state.check_or_call()
        else:
            self._fold_or_check(state)

    def _postflop(self, state: State) -> None:
        s = self.style
        strength = made_strength(state, state.actor_index)
        bet = state.total_pot_amount * 2 // 3

        if state.checking_or_calling_amount == 0:
            if strength >= s.bet_strength or self.rng.random() < s.bluff:
                self._raise_to(state, bet)
            else:
                state.check_or_call()
        elif strength > s.bet_strength:
            self._raise_to(state, max(state.bets) * 3)
        elif strength >= s.call_strength or self.rng.random() < s.call_down:
            state.check_or_call()
        else:
            state.fold()
