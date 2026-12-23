"""노리밋 홀덤 한 판을 봇끼리 진행하고 PHH로 저장한다."""

import random
import sys
from collections import deque
from datetime import datetime
from functools import partial
from pathlib import Path

from pokerkit import Automation, HandHistory, NoLimitTexasHoldem

CHIP_UNIT = 100  # 가장 작은 칩. 펍마다 다르지만 일단 100으로 둔다.
CHIPS = (100, 500, 1000, 5000, 25000, 100000)  # 칩 종류(가정: 흔한 토너먼트 칩 세트). 토너먼트는 필요 없어진 작은 칩을 컬러업한다

# 카드 딜링은 자동화하지 않고 rng로 섞은 덱에서 직접 나눠 시드만으로 재현되게 한다.
AUTOMATIONS = (
    Automation.ANTE_POSTING,
    Automation.BET_COLLECTION,
    Automation.BLIND_OR_STRADDLE_POSTING,
    Automation.CARD_BURNING,
    Automation.HOLE_CARDS_SHOWING_OR_MUCKING,
    Automation.HAND_KILLING,
    Automation.CHIPS_PUSHING,
    Automation.CHIPS_PULLING,
)


def chip_divmod(amount: int, count: int, unit: int = CHIP_UNIT) -> tuple[int, int]:
    """팟을 칩 단위로 나눈다. 남는 칩은 PokerKit이 버튼 왼쪽에 가장 가까운 승자에게 준다."""
    quotient, remainder = divmod(amount // unit, count)
    return quotient * unit, remainder * unit + amount % unit


def chip_unit(state) -> int:
    """이 판의 가장 작은 칩(베팅 단위). play_hand가 정한 값이고, 그 밖에서 만든 상태는 CHIP_UNIT이다."""
    return getattr(state, "chip_unit", CHIP_UNIT)


def play_hand(bots, stacks, sb, bb, bb_ante, rng, names=None, dead_sb=False, unit=CHIP_UNIT):
    """한 판을 끝까지 진행하고 최종 상태와 HandHistory를 돌려준다.

    bots와 stacks는 포지션 순서(SB, BB, ..., 버튼)다. 헤즈업이면 PokerKit이
    마지막 좌석(버튼)을 SB로 바꿔 준다. BB 앤티는 BB가 낸다.
    dead_sb면 SB 자리가 비어 SB 없이 진행한다. 이때 순서는 (BB, ..., 버튼)이고 0번이 BB다.
    hand_start(names, state)나 hand_over(state)가 있는 플레이어에게는 판 시작과 끝을 알린다.
    unit은 지금 쓰는 가장 작은 칩이다(컬러업하면 커진다). 베팅과 팟 나누기가 이 단위를 따른다.
    """
    antes, blinds = ({0: bb_ante}, (bb,)) if dead_sb else ({1: bb_ante}, (sb, bb))
    game = NoLimitTexasHoldem(AUTOMATIONS, False, antes, blinds, bb, divmod=partial(chip_divmod, unit=unit))
    state = game(stacks, len(stacks))
    state.chip_unit = unit

    deck = sorted(state.deck_cards, key=repr)
    rng.shuffle(deck)
    state.deck_cards = deque(deck)
    _notify(bots, "hand_start", names, state)

    while state.status:
        if state.can_deal_hole():
            state.deal_hole()
        elif state.can_deal_board():
            state.deal_board()
        else:
            bots[state.actor_index].act(state)
    _notify(bots, "hand_over", state)
    return state, HandHistory.from_game_state(game, state, ante_trimming_status=False)


def record_path(structure: str, seed: int) -> Path:
    """기록 파일 경로. 같은 구조·시드로 다시 쳐도 덮어쓰지 않게 저장 시각을 붙인다."""
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    return Path("records") / f"{Path(structure).stem}-{seed}-{stamp}.phhs"


def _notify(bots, hook, *args):
    for bot in bots:
        if hasattr(bot, hook):
            getattr(bot, hook)(*args)


if __name__ == "__main__":
    from bots.random_bot import RandomBot

    seed = int(sys.argv[1]) if len(sys.argv) > 1 else 0
    rng = random.Random(seed)
    _, hh = play_hand([RandomBot(rng) for _ in range(6)], (20000,) * 6, 100, 200, 0, rng)

    path = Path("records") / f"hand-{seed}.phh"
    path.parent.mkdir(exist_ok=True)
    with path.open("wb") as fp:
        hh.dump(fp)
    print(path)
