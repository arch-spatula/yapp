"""프리플랍 올인 에퀴티 표(169 × 169 핸드 클래스)를 몬테카를로로 만들고 읽는다.

레인지 표 페이지가 블러프 레이즈의 EV를 계산할 때 쓴다. 표는 한 번 만들어 equity.json에 저장한다.
다시 만들기: python -m simulations.equity [--samples 2000] (8코어로 수십 분 걸린다)
"""

import argparse
import json
import random
from functools import cache
from multiprocessing import Pool
from pathlib import Path

from pokerkit import Card, StandardHighHand

from bots.ranges import GRID

PATH = Path(__file__).with_name("equity.json")
HANDS = [hand for row in GRID for hand in row]
SUITS = "shdc"
DECK = [r + s for r in "AKQJT98765432" for s in SUITS]
CARDS = {c: next(iter(Card.parse(c))) for c in DECK}  # 카드 이름 → pokerkit 카드(한 번만 바꾼다)


def deal(hand: str, used: set[str]) -> list[str] | None:
    """핸드 클래스('A5s', 'KQo', '77')에 맞는 카드 두 장을 used와 겹치지 않게 무작위로 고른다."""
    r1, r2 = hand[0], hand[1]
    if len(hand) == 2:
        pairs = [(r1 + a, r2 + b) for i, a in enumerate(SUITS) for b in SUITS[i + 1:]]
    elif hand[2] == "s":
        pairs = [(r1 + s, r2 + s) for s in SUITS]
    else:
        pairs = [(r1 + a, r2 + b) for a in SUITS for b in SUITS if a != b]
    pairs = [p for p in pairs if not used & set(p)]
    return list(random.choice(pairs)) if pairs else None


def matchup(args) -> tuple[int, int, float]:
    i, j, samples, seed = args
    random.seed(seed)
    wins = 0.0
    done = 0
    while done < samples:
        hero = deal(HANDS[i], set())
        villain = deal(HANDS[j], set(hero))
        if villain is None:  # 'AA' 대 'AA'처럼 남은 카드가 없는 경우는 다시 고른다
            continue
        rest = [c for c in DECK if c not in hero and c not in villain]
        board = random.sample(rest, 5)
        table = [CARDS[c] for c in board]
        a = StandardHighHand.from_game([CARDS[c] for c in hero], table)
        b = StandardHighHand.from_game([CARDS[c] for c in villain], table)
        wins += 1.0 if a > b else 0.5 if a == b else 0.0
        done += 1
    return i, j, wins / samples


def build(samples: int) -> None:
    jobs = [(i, j, samples, i * 1000 + j) for i in range(len(HANDS)) for j in range(i, len(HANDS))]
    table = [[0.5] * len(HANDS) for _ in HANDS]
    with Pool() as pool:
        for i, j, e in pool.imap_unordered(matchup, jobs, chunksize=64):
            table[i][j], table[j][i] = e, 1 - e
    PATH.write_text(json.dumps({"samples": samples, "hands": HANDS,
                                "equity": [[round(e, 3) for e in row] for row in table]}))


@cache
def _table() -> tuple[dict[str, int], list[list[float]]]:
    data = json.loads(PATH.read_text())
    return {h: i for i, h in enumerate(data["hands"])}, data["equity"]


def equity(hero: str, villain: str) -> float:
    """hero 핸드 클래스가 villain 핸드 클래스를 상대로 올인했을 때의 에퀴티(0~1)."""
    index, table = _table()
    return table[index[hero]][index[villain]]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="프리플랍 올인 에퀴티 표를 만듭니다.")
    parser.add_argument("--samples", type=int, default=2000, help="매치업마다 돌릴 보드 수(2000이면 오차 약 ±1%%)")
    build(parser.parse_args().samples)
