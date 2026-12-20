"""성향별 규칙 기반 봇. 성향 목록은 STYLES에 있다.

프리플랍은 Chen 공식 점수로, 포스트플랍은 완성된 족보 등급과 드로우 아웃 수로 판단한다.
"""

import math
import random
from collections import Counter
from dataclasses import dataclass

from pokerkit import BoardDealing, CompletionBettingOrRaisingTo, Label, StandardHighHand, State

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


def board_strength(board: list[str]) -> int:
    """보드 3~4장만으로 만든 족보 등급. 이때는 스트레이트와 플러시가 나올 수 없다."""
    counts = sorted(Counter(c[0] for c in board).values(), reverse=True)
    if counts[0] == 4:
        return 7
    return {3: 3, 2: 2 if counts[:2] == [2, 2] else 1}.get(counts[0], 0)


KICKER_ONLY = {0, 1, 3, 7}  # 보드와 같은 등급이면 키커 차이뿐인 족보(하이카드, 페어, 트립스, 포카드)


def made_strength(state: State, player: int) -> int:
    """내 카드가 보탠 족보 등급(0=하이카드 ~ 8=스트레이트 플러시).

    보드만으로 만든 족보보다 낫지 않으면 0이다. 보드 5장이 다 깔리면 실제 족보 값으로 비교해서,
    보드 스트레이트 위의 더 높은 스트레이트 같은 같은 등급의 더 좋은 패는 인정하고 키커 차이는 인정하지 않는다.
    투 페어 보드에서는 내 카드가 페어를 이뤄 투 페어가 바뀌었을 때만 인정한다.
    보드 페어 위의 페어·투 페어는 한 등급 내린다.
    """
    hand = state.get_hand(player, 0, 0)
    strength = LABEL_ORDER.index(hand.entry.label)
    board = [repr(c) for c in state.get_board_cards(0)]
    board_hand = StandardHighHand("".join(board)) if len(board) == 5 else None
    board_label = LABEL_ORDER.index(board_hand.entry.label) if board_hand else board_strength(board)
    if strength == board_label == 2:
        pairs = {rank for rank, count in Counter(repr(c)[0] for c in hand.cards).items() if count == 2}
        if not pairs & {repr(c)[0] for c in state.hole_cards[player]}:
            return 0
    elif strength == board_label and (board_hand is None or strength in KICKER_ONLY or hand <= board_hand):
        return 0
    board_paired = len({c[0] for c in board}) < len(board)
    if board_paired and strength in (1, 2):
        strength -= 1
    return strength


def draw_outs(state: State, player: int) -> int:
    """플랍·턴에서 내 카드가 들어간 플러시·스트레이트 드로우의 아웃 수(근사). 리버와 이미 완성된 패는 0이다.

    플러시 드로우 9, 양방향 스트레이트 8, 거트샷 4이고, 둘이 겹치면 서로 겹치는 2장을 뺀다.
    """
    board = [repr(c) for c in state.get_board_cards(0)]
    if len(board) not in (3, 4):
        return 0
    if LABEL_ORDER.index(state.get_hand(player, 0, 0).entry.label) >= 4:  # 스트레이트 이상
        return 0
    hole = [repr(c) for c in state.hole_cards[player]]
    cards = hole + board

    flush = any(sum(c[1] == h[1] for c in cards) == 4 for h in hole)

    def values(rank):
        value = RANK_ORDER.index(rank) + 2
        return {value, 1} if value == 14 else {value}  # A는 1로도 쓴다

    every = set().union(*(values(c[0]) for c in cards))
    mine = set().union(*(values(c[0]) for c in hole))
    completions = set()
    for low in range(1, 11):
        window = set(range(low, low + 5))
        missing = window - every
        if len(missing) == 1 and window & mine:
            completions |= missing
    straight = min(4 * len(completions), 8)
    return 9 * flush + straight - (2 if flush and straight else 0)


def preflop_raiser(state: State) -> int | None:
    """프리플랍에서 마지막으로 레이즈한 플레이어."""
    raiser = None
    for operation in state.operations:
        if isinstance(operation, BoardDealing):
            break
        if isinstance(operation, CompletionBettingOrRaisingTo):
            raiser = operation.player_index
    return raiser


TILT_LOSS = 0.3  # 한 판에 판 시작 스택의 이만큼을 잃으면 틸트에 빠진다
TILT_HANDS = 10  # 틸트가 이어지는 판 수
SCARED_POT = 0.5  # 팟이 남은 스택의 이만큼을 넘으면 겁먹는다
SCARED_RAISE = 0.15  # 프리플랍 레이즈가 스택의 이만큼을 넘으면 겁먹는다


@dataclass(frozen=True)
class Style:
    name: str
    label: str  # 화면과 라벨 비교에 쓰는 한국어 이름
    weight: int  # 필드에서 만날 빈도(상대 비율). 조사된 자료가 없어 가정한 값이다.
    open_score: float  # 아무도 레이즈하지 않았을 때 레이즈할 최소 점수
    call_score: float  # 콜(림프 포함)할 최소 점수
    reraise_score: float  # 레이즈에 다시 레이즈할 최소 점수
    push_score: float  # 숏스택일 때 올인할 최소 점수
    bet_strength: int  # 포스트플랍 밸류 베팅 최소 족보 등급
    call_strength: int  # 포스트플랍 콜 최소 족보 등급
    bluff: float  # 체크로 넘어왔을 때 블러프 베팅 확률
    call_down: float  # 약한 패로도 콜할 확률
    bet_size: float = 2 / 3  # 포스트플랍 베팅 크기(팟 대비)
    semi_bluff: float = 0.3  # 체크로 넘어왔을 때 드로우(아웃 8개 이상)로 베팅할 확률
    chase: bool = False  # 팟 오즈와 상관없이 드로우를 따라간다
    ace_bonus: float = 0  # A가 있으면 프리플랍 점수에 더하고, A 원페어를 투 페어처럼 친다
    donk: float = 0  # 프리플랍 레이저보다 먼저 행동할 때 먼저 베팅할 확률
    tilt: bool = False  # 큰 팟을 잃으면 TILT_HANDS판 동안 매니악처럼 친다
    bluff_streets: int = 3  # 블러프하는 마지막 스트리트(1=플랍)
    river_call_down: float | None = None  # 리버에서만 쓰는 call_down
    buy_in: float = 1.0  # 캐시 게임 바이인 비율
    push_bb: int = 12  # 스택이 이 BB 이하면 올인 아니면 폴드
    trap: int = 99  # 이 족보 등급 이상이면 턴까지 체크·콜로 숨긴다
    check_raise: float = 0  # 페어 이상일 때 체크레이즈를 노리고 체크할 확률
    min_raise: bool = False  # 레이즈와 베팅을 최소 금액으로 한다
    scared: bool = False  # 판이 스택에 비해 커지면 몸을 사린다
    bubble_tighten: float = 0  # 토너먼트 버블 근처에서 프리플랍 점수에서 뺀다


# 빈도(weight)는 레크리에이션 위주인 국내 펍 필드를 가정한 상대 비율이다.
TAG = Style("TAG", "TAG", 14, open_score=8, call_score=9, reraise_score=11, push_score=7,
            bet_strength=1, call_strength=1, bluff=0.15, call_down=0.0, semi_bluff=0.5)
LAG = Style("LAG", "LAG", 8, open_score=5, call_score=6, reraise_score=9, push_score=5,
            bet_strength=1, call_strength=1, bluff=0.35, call_down=0.1, semi_bluff=0.7)
STATION = Style("STATION", "콜링 스테이션", 14, open_score=12, call_score=2, reraise_score=15, push_score=6,
                bet_strength=2, call_strength=1, bluff=0.02, call_down=0.6, semi_bluff=0.1)
NIT = Style("NIT", "닛", 10, open_score=10, call_score=12, reraise_score=14, push_score=10,
            bet_strength=2, call_strength=2, bluff=0.03, call_down=0.0, semi_bluff=0.1)
# 아무 패로나 레이즈하고 끝없이 몰아붙인다 (VPIP 40%+, PFR 30%+, 3벳 12%+ 수준).
MANIAC = Style("MANIAC", "매니악", 5, open_score=2, call_score=3, reraise_score=6, push_score=3,
               bet_strength=0, call_strength=1, bluff=0.7, call_down=0.3, bet_size=1.0, semi_bluff=0.9)
# 좋은 패만 하지만 레이즈보다 콜로 따라가고, 강한 패가 아니면 베팅하지 않는다.
TIGHT_PASSIVE = Style("TIGHT_PASSIVE", "타이트 패시브", 14, open_score=14, call_score=8, reraise_score=16,
                      push_score=9, bet_strength=2, call_strength=1, bluff=0.02, call_down=0.0, bet_size=0.5,
                      semi_bluff=0.05)
# 오픈과 C벳은 공격적이지만 반격(3벳, 레이즈)을 받으면 강한 패가 아니면 접는다.
GLASS_CANNON = Style("GLASS_CANNON", "유리대포", 8, open_score=5, call_score=11, reraise_score=13, push_score=8,
                     bet_strength=1, call_strength=2, bluff=0.5, call_down=0.0, semi_bluff=0.6)
# 림프와 콜이 많고 약한 패로도 따라가지만 끝까지 가지는 않는 약한 레크리에이션 플레이어.
FISH = Style("FISH", "피쉬", 22, open_score=11, call_score=4, reraise_score=14, push_score=6,
             bet_strength=1, call_strength=1, bluff=0.1, call_down=0.3, bet_size=0.5, semi_bluff=0.2)
# 아주 느슨하게 큰 판을 벌인다. 거의 모든 패로 들어가고 크게 베팅하며 큰 베팅에도 콜한다 (VPIP 50%+).
WHALE = Style("WHALE", "고래", 5, open_score=7, call_score=0, reraise_score=10, push_score=4,
              bet_strength=1, call_strength=0, bluff=0.3, call_down=0.5, bet_size=1.2, semi_bluff=0.4)
# 드로우라면 팟 오즈와 상관없이 끝까지 따라간다.
DRAW_CHASER = Style("DRAW_CHASER", "드로우 체이서", 6, open_score=11, call_score=4, reraise_score=14, push_score=6,
                    bet_strength=1, call_strength=1, bluff=0.05, call_down=0.1, bet_size=0.5, chase=True)
# A가 들어 있으면 아무 패나 들어가고, A 원페어에 집착한다.
ACE_MAGNET = Style("ACE_MAGNET", "에이스 매그넷", 6, open_score=9, call_score=6, reraise_score=13, push_score=6,
                   bet_strength=1, call_strength=1, bluff=0.1, call_down=0.2, ace_bonus=6)
# 프리플랍 레이저 앞에서 먼저 베팅(동크 베팅)으로 나간다.
DONK_BETTOR = Style("DONK_BETTOR", "동크 베터", 5, open_score=11, call_score=5, reraise_score=14, push_score=6,
                    bet_strength=1, call_strength=1, bluff=0.1, call_down=0.3, bet_size=0.5, donk=0.6)
# 평소에는 TAG처럼 치다가 큰 팟을 잃으면 한동안 매니악처럼 친다.
TILTER = Style("TILTER", "틸터", 5, open_score=8, call_score=9, reraise_score=11, push_score=7,
               bet_strength=1, call_strength=1, bluff=0.15, call_down=0.0, semi_bluff=0.5, tilt=True)
# 아래는 드물게 만나는 유형이다.
# C벳까지는 하지만 플랍이 안 맞으면 턴부터 포기한다.
FIT_OR_FOLD = Style("FIT_OR_FOLD", "핏 오어 폴드", 1, open_score=7, call_score=8, reraise_score=11, push_score=7,
                    bet_strength=1, call_strength=1, bluff=0.6, call_down=0.0, bluff_streets=1)
# 앞 스트리트는 보통이지만 리버 베팅은 블러프로 의심해 자주 콜한다.
HERO_CALLER = Style("HERO_CALLER", "히어로 콜러", 1, open_score=8, call_score=8, reraise_score=11, push_score=7,
                    bet_strength=1, call_strength=1, bluff=0.15, call_down=0.0, river_call_down=0.7)
# 캐시 게임에서 바이인의 25%만 사서 올인 아니면 폴드로 친다.
SHORT_STACKER = Style("SHORT_STACKER", "숏스태커", 1, open_score=9, call_score=11, reraise_score=11, push_score=7,
                      bet_strength=1, call_strength=2, bluff=0.1, call_down=0.0, buy_in=0.25, push_bb=25)
# 트립스 이상이면 턴까지 체크·콜로 숨겼다가 리버에서 레이즈한다.
TRAPPER = Style("TRAPPER", "트래퍼", 1, open_score=10, call_score=7, reraise_score=14, push_score=8,
                bet_strength=1, call_strength=1, bluff=0.05, call_down=0.1, trap=3)
# 페어 이상이면 체크했다가 베팅이 오면 레이즈한다.
CHECK_RAISER = Style("CHECK_RAISER", "체크레이저", 1, open_score=8, call_score=9, reraise_score=11, push_score=7,
                     bet_strength=1, call_strength=1, bluff=0.1, call_down=0.0, check_raise=0.6)
# 오픈, 레이즈, 베팅을 모두 최소 금액으로 한다.
MIN_RAISER = Style("MIN_RAISER", "민레이저", 1, open_score=8, call_score=7, reraise_score=11, push_score=7,
                   bet_strength=1, call_strength=1, bluff=0.2, call_down=0.1, min_raise=True)
# 판이 스택에 비해 커지면 갑자기 몸을 사린다.
SCARED_MONEY = Style("SCARED_MONEY", "겁먹은 돈", 1, open_score=10, call_score=9, reraise_score=13, push_score=9,
                     bet_strength=1, call_strength=1, bluff=0.1, call_down=0.1, scared=True)
# 평소에는 TAG처럼 치다가 토너먼트 버블 근처에서 극단적으로 조인다.
BUBBLE_NIT = Style("BUBBLE_NIT", "버블 닛", 1, open_score=8, call_score=9, reraise_score=11, push_score=7,
                   bet_strength=1, call_strength=1, bluff=0.15, call_down=0.0, semi_bluff=0.5, bubble_tighten=5)
# 솔버 없이 흉내만 낸 근사다. 블러프·세미블러프와 방어 콜을 고르게 섞는다.
BALANCED_REG = Style("BALANCED_REG", "균형형 레귤러(근사)", 1, open_score=7, call_score=8, reraise_score=10,
                     push_score=6, bet_strength=1, call_strength=1, bluff=0.25, call_down=0.3, semi_bluff=0.6)
MAJOR_WEIGHT = 5  # 빈도가 이 이상이면 주요 성향(빠른 라벨에 바로 보인다)
STYLES = (TAG, LAG, STATION, NIT, MANIAC, TIGHT_PASSIVE, GLASS_CANNON, FISH, WHALE,
          DRAW_CHASER, ACE_MAGNET, DONK_BETTOR, TILTER,
          FIT_OR_FOLD, HERO_CALLER, SHORT_STACKER, TRAPPER, CHECK_RAISER, MIN_RAISER, SCARED_MONEY, BUBBLE_NIT,
          BALANCED_REG)


class StyleBot:
    def __init__(self, style: Style, rng: random.Random):
        self.style = style  # 실제 성향. 틸트 중에도 바뀌지 않는다.
        self.rng = rng
        self.tilt_hands = 0
        self.on_bubble = False
        self._seat = None  # 이번 판에서 내 자리(행동했을 때만 안다)
        self._check_raise = None  # 체크레이즈를 노리고 체크한 (판, 스트리트)

    @property
    def playing(self) -> Style:
        """지금 쓰는 성향. 틸트 중이면 매니악처럼 친다."""
        return MANIAC if self.tilt_hands else self.style

    def buy_in_amount(self, amount: int) -> int:
        return max(CHIP_UNIT, round(amount * self.style.buy_in / CHIP_UNIT) * CHIP_UNIT)

    def bubble(self, on: bool) -> None:
        self.on_bubble = on

    def hand_over(self, state: State) -> None:
        if self.tilt_hands:
            self.tilt_hands -= 1
        if self.style.tilt and self._seat is not None:
            start = state.starting_stacks[self._seat]
            if start - state.stacks[self._seat] >= TILT_LOSS * start:
                self.tilt_hands = TILT_HANDS
        self._seat = None
        self._check_raise = None

    def act(self, state: State) -> None:
        self._seat = state.actor_index
        if state.street_index == 0:
            self._preflop(state)
        else:
            self._postflop(state)

    def _chance(self, probability: float) -> bool:
        return probability > 0 and self.rng.random() < probability

    def _raise_to(self, state: State, amount: float) -> None:
        if not state.can_complete_bet_or_raise_to():
            state.check_or_call()
            return
        low = state.min_completion_betting_or_raising_to_amount
        high = state.max_completion_betting_or_raising_to_amount
        amount = round(amount / CHIP_UNIT) * CHIP_UNIT
        if self.playing.min_raise and amount < high:
            amount = low
        state.complete_bet_or_raise_to(min(max(amount, low), high))

    def _fold_or_check(self, state: State) -> None:
        if state.can_fold():
            state.fold()
        else:
            state.check_or_call()

    def _preflop(self, state: State) -> None:
        s = self.playing
        player = state.actor_index
        bb = max(state.blinds_or_straddles)
        hole = state.hole_cards[player]
        score = chen_score(hole)
        if any(repr(c)[0] == "A" for c in hole):
            score += s.ace_bonus
        if self.on_bubble:
            score -= s.bubble_tighten
        top_bet = max(state.bets)
        stack = state.stacks[player] + state.bets[player]

        if stack <= s.push_bb * bb:
            if score >= s.push_score:
                self._raise_to(state, stack)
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
        elif s.scared and top_bet > SCARED_RAISE * stack:
            self._fold_or_check(state)
        elif score >= s.call_score:
            state.check_or_call()
        else:
            self._fold_or_check(state)

    def _postflop(self, state: State) -> None:
        s = self.playing
        player = state.actor_index
        street = state.street_index
        strength = made_strength(state, player)
        hole = [repr(c)[0] for c in state.hole_cards[player]]
        board = [repr(c)[0] for c in state.get_board_cards(0)]
        if s.ace_bonus and strength == 1 and "A" in hole and ("A" in board or hole == ["A", "A"]):
            strength = 2
        outs = draw_outs(state, player)
        bluff, call_down, semi_bluff = s.bluff, s.call_down, s.semi_bluff
        if street > s.bluff_streets:
            bluff = semi_bluff = 0
        if street == 3 and s.river_call_down is not None:
            call_down = s.river_call_down
        if s.scared and state.total_pot_amount > SCARED_POT * state.stacks[player]:
            strength -= 1
            bluff = call_down = semi_bluff = 0
        to_call = state.checking_or_calling_amount
        bet = state.total_pot_amount * s.bet_size
        trapping = strength >= s.trap and street < 3

        if to_call == 0:
            raiser = preflop_raiser(state)
            donk_spot = raiser not in (None, player) and raiser in state.actor_indices
            if donk_spot and self._chance(s.donk):
                self._raise_to(state, bet)
            elif trapping:
                state.check_or_call()
            elif strength >= 1 and self._chance(s.check_raise):
                self._check_raise = (id(state), street)
                state.check_or_call()
            elif strength >= s.bet_strength or self.rng.random() < bluff or (outs >= 8 and self._chance(semi_bluff)):
                self._raise_to(state, bet)
            else:
                state.check_or_call()
            return

        pot_odds = to_call / (state.total_pot_amount + to_call)
        # 다음 한 장에 맞을 확률은 아웃 × 2%로 근사한다. 플랍에서 콜하면 올인이라 두 장을 다 보면 아웃 × 4%.
        all_in = to_call >= state.stacks[player]
        equity = outs * (4 if street == 1 and all_in else 2) / 100
        check_raising = self._check_raise == (id(state), street) and strength >= 1
        if trapping:
            state.check_or_call()
        elif strength > s.bet_strength or check_raising:
            self._raise_to(state, max(state.bets) * 3)
        elif strength >= s.call_strength or equity >= pot_odds or (s.chase and outs) or self.rng.random() < call_down:
            state.check_or_call()
        else:
            state.fold()
