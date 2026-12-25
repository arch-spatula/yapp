"""팟오즈 판단용 에쿼티 표: 169가지 핸드가 자리별 오픈 레인지(ranges.toml의 open)와 숏스택 푸시 레인지
(short.push, SB 전용 short.push_sb)를 상대로 가진 프리플랍 에쿼티.

봇은 블라인드에서 오픈을 받으면 이 에쿼티에 실현율을 곱해 콜 가격과 비교하고(bots/styles.py의 StyleBot._blind_call),
짧은 올인을 받으면 에쿼티를 그대로 콜 가격과 비교한다(StyleBot._shove_call).
표는 몬테카를로로 한 번 계산해 blind_equity.json에 둔다. ranges.toml의 open이나 short.push를 바꾸면 다시 만든다:
    python -m bots.blind_equity
"""

import json
import random
from multiprocessing import Pool
from pathlib import Path

from pokerkit import StandardHighHand

from bots.ranges import HANDS, RANGES, RANKS, parse

PATH = Path(__file__).with_name("blind_equity.json")
SAMPLES = 1500  # (핸드, 오픈 자리)마다 뽑는 수. 오차는 대략 ±1.3%p
SUITS = "shdc"
DECK = [r + s for r in RANKS for s in SUITS]
TARGETS = {**RANGES["open"], "push": RANGES["short"]["push"], "push_sb": RANGES["short"]["push_sb"]}  # 표 이름 → 상대 레인지


def combos_of(hand: str) -> list[tuple[str, str]]:
    r1, r2 = hand[0], hand[1]
    if len(hand) == 2:
        return [(r1 + a, r2 + b) for i, a in enumerate(SUITS) for b in SUITS[i + 1:]]
    if hand[2] == "s":
        return [(r1 + a, r2 + a) for a in SUITS]
    return [(r1 + a, r2 + b) for a in SUITS for b in SUITS if a != b]


def equity(args: tuple[str, str]) -> float:
    hand, seat = args
    rng = random.Random(f"{hand}{seat}")
    villain = [c for h in parse(TARGETS[seat]) for c in combos_of(h)]
    mine = combos_of(hand)
    win = total = 0.0
    while total < SAMPLES:
        h, v = rng.choice(mine), rng.choice(villain)
        if set(h) & set(v):
            continue
        board = "".join(rng.sample([c for c in DECK if c not in h and c not in v], 5))
        a = StandardHighHand.from_game("".join(h), board)
        b = StandardHighHand.from_game("".join(v), board)
        win += 1 if a > b else 0.5 if a == b else 0
        total += 1
    return win / total


def compute() -> dict[str, dict[str, float]]:
    jobs = [(hand, seat) for seat in TARGETS for hand in HANDS]
    with Pool() as pool:
        values = pool.map(equity, jobs, chunksize=8)
    table: dict[str, dict[str, float]] = {}
    for (hand, seat), value in zip(jobs, values):
        table.setdefault(seat, {})[hand] = round(value, 3)
    return table


if __name__ == "__main__":
    PATH.write_text(json.dumps(compute(), indent=0))
    print(f"저장 → {PATH}")
