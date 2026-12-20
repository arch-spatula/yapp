"""핸드 레인지: 표기 파싱, 13×13 표, 넓히기·좁히기.

표기는 포커 책·솔버와 같다. 페어는 'QQ', 수딧은 'AKs', 오프수딧은 'AKo', 둘 다는 'AK'.
'22+'(22~AA), 'A2s+'(A2s~AKs), 'A5s-A2s'(A5s~A2s), 'QQ-88'처럼 묶어 쓸 수 있다.
13×13 표는 대각선이 페어, 오른쪽 위가 수딧, 왼쪽 아래가 오프수딧이다.
"""

import argparse
import math
import tomllib
from pathlib import Path

RANKS = "AKQJT98765432"
CHEN_HIGH = {"A": 10, "K": 8, "Q": 7, "J": 6, "T": 5}
RANGES = tomllib.loads(Path(__file__).with_name("ranges.toml").read_text())


def _hand(r1: str, r2: str, suffix: str = "") -> str:
    """두 랭크를 높은 쪽이 앞인 핸드 이름으로 만든다."""
    high, low = sorted((r1, r2), key=RANKS.index)
    return high + low if high == low else high + low + suffix


GRID = [[_hand(r1, r2, "s" if i < j else "o") for j, r2 in enumerate(RANKS)] for i, r1 in enumerate(RANKS)]
HANDS = [hand for row in GRID for hand in row]


def combos(hand: str) -> int:
    return 6 if len(hand) == 2 else 4 if hand[2] == "s" else 12


def hand_class(cards) -> str:
    """홀 카드 두 장을 핸드 이름('AKs' 등)으로 바꾼다."""
    (r1, s1), (r2, s2) = (repr(c)[:2] for c in cards)
    return _hand(r1, r2, "s" if s1 == s2 else "o")


def chen(hand: str) -> int:
    """Bill Chen의 프리플랍 핸드 점수(대략 -1 ~ 20, 0.5는 올림)."""
    r1, r2 = hand[0], hand[1]
    high = CHEN_HIGH.get(r1, (12 - RANKS.index(r1)) / 2 + 1)
    if r1 == r2:
        return max(high * 2, 5)
    score = high + (2 if hand.endswith("s") else 0)
    gap = RANKS.index(r2) - RANKS.index(r1) - 1
    score -= {0: 0, 1: 1, 2: 2, 3: 4}.get(gap, 5)
    if gap <= 1 and RANKS.index(r1) > RANKS.index("Q"):
        score += 1
    return math.ceil(score)


# 넓히거나 좁힐 때 쓰는 강한 순서. Chen 점수가 같으면 페어, 수딧, 오프수딧, 높은 카드 순이다.
ORDER = sorted(HANDS, key=lambda h: (-chen(h), len(h) != 2, h.endswith("o"), RANKS.index(h[0]), RANKS.index(h[1])))


def _expand(token: str) -> list[str]:
    if "-" in token:
        top, bottom = token.split("-")
        pairs = len(top) == 2 and top[0] == top[1]
        same_shape = (top[0], top[2:]) == (bottom[0], bottom[2:]) if not pairs else bottom[0] == bottom[1]
        column = 0 if pairs else 1  # 'QQ-88'은 페어 랭크, 'A5s-A2s'는 두 번째 카드가 바뀐다
        if not same_shape or RANKS.index(top[column]) > RANKS.index(bottom[column]):
            raise ValueError(f"범위는 높은 쪽-낮은 쪽으로 같은 모양끼리 씁니다: {token}")
        if pairs:
            return [r + r for r in RANKS[RANKS.index(top[0]):RANKS.index(bottom[0]) + 1]]
        high, suffix = top[0], top[2:]
        return [high + r + suffix for r in RANKS[RANKS.index(top[1]):RANKS.index(bottom[1]) + 1]]
    if token.endswith("+"):
        base = token[:-1]
        if len(base) == 2 and base[0] == base[1]:  # '22+'
            return [r + r for r in RANKS[:RANKS.index(base[0]) + 1]]
        high, suffix = base[0], base[2:]
        return [high + r + suffix for r in RANKS[RANKS.index(high) + 1:RANKS.index(base[1]) + 1]]
    if len(token) == 2 and token[0] != token[1]:  # 'AK' = AKs + AKo
        return [token + "s", token + "o"]
    return [token]


def parse(text: str) -> frozenset[str]:
    hands = set()
    for token in filter(None, (t.strip() for t in text.split(","))):
        for hand in _expand(token):
            if hand not in HANDS:
                raise ValueError(f"알 수 없는 핸드 표기: {token}")
            hands.add(hand)
    return frozenset(hands)


def scale(hands: frozenset[str], factor: float) -> frozenset[str]:
    """콤보 수가 factor배에 가장 가깝도록 ORDER 순서로 강한 핸드를 더하거나 약한 핸드를 뺀다."""
    if factor == 1 or not hands:
        return hands
    target = sum(map(combos, hands)) * factor
    result = set(hands)
    total = sum(map(combos, result))
    if factor > 1:
        for hand in ORDER:
            if hand not in result:
                if total + combos(hand) - target > target - total:  # 더하면 목표에서 더 멀어진다
                    break
                result.add(hand)
                total += combos(hand)
    else:
        for hand in reversed(ORDER):
            if hand in result:
                if target - (total - combos(hand)) > total - target:  # 빼면 목표에서 더 멀어진다
                    break
                result.remove(hand)
                total -= combos(hand)
    return frozenset(result)


def percent(hands) -> float:
    return 100 * sum(map(combos, hands)) / 1326


def table(raise_hands, call_hands=frozenset(), color: bool = True) -> str:
    """13×13 레인지 표. 레이즈는 빨강(R), 콜은 초록(C), 나머지는 폴드."""
    lines = []
    for row in GRID:
        cells = []
        for hand in row:
            mark = "R" if hand in raise_hands else "C" if hand in call_hands else "."
            if color:
                code = {"R": "41;97", "C": "42;30", ".": "90"}[mark]
                cells.append(f"\x1b[{code}m{hand:^5}\x1b[0m")
            else:
                cells.append(f"{hand:>4}{mark}")
        lines.append(" ".join(cells))
    return "\n".join(lines)


if __name__ == "__main__":
    from bots.styles import BASE_STYLES, TRAITS, combine, preflop_ranges

    parser = argparse.ArgumentParser(description="성향별 프리플랍 레인지를 13×13 표로 보여 줍니다.")
    parser.add_argument("style", nargs="?", default="TAG", help="기본 성향 이름(예: TAG, 피쉬)")
    parser.add_argument("traits", nargs="*", help="덧붙일 습관 이름(예: '에이스 매그넷')")
    parser.add_argument("--no-color", action="store_true")
    args = parser.parse_args()
    base = next((s for s in BASE_STYLES if args.style in (s.name, s.label)), None)
    traits = [next((t for t in TRAITS if name in (t.name, t.label)), None) for name in args.traits]
    if base is None or None in traits:
        parser.error("기본 성향: " + ", ".join(s.label for s in BASE_STYLES)
                     + " / 습관: " + ", ".join(t.label for t in TRAITS))
    style = combine(base, *traits)
    for title, raise_hands, call_hands in preflop_ranges(style):
        share = f"레이즈 {percent(raise_hands):.0f}%" + (f" · 콜 {percent(call_hands - raise_hands):.0f}%" if call_hands else "")
        print(f"\n{style.label} · {title} ({share})")
        print(table(raise_hands, call_hands, color=not args.no_color))
