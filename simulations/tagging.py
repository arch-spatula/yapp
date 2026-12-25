"""태깅 문제(/quiz/tag): 성향 봇들끼리 친 판들을 보여 주고, 한 자리의 성향을 맞히게 한다.

내가 폴드한 뒤 테이블을 지켜보는 상황이다. 판마다 버튼이 한 칸씩 돌고 스택은 START_BB로 다시 맞춘다.
보이는 것: 모든 자리의 액션(BB 단위)과 보드, 쇼다운에서 공개된 핸드. 숨은 핸드는 보이지 않는다.
정답: 그 자리의 기본 성향과 분류(레크·레귤러, range_table.GROUPS)와 습관. 해설에 VPIP·PFR 같은 통계를 보인다.
"""

import random

from bots.styles import BASE_STYLES, StyleBot, random_style
from simulations.hand import play_hand
from simulations.human import position
from simulations.range_table import GROUPS

SIZE = 6
HANDS = 20  # 한 문제에 보이는 판 수
START_BB = 50
SB, BB = 100, 200  # 칩(BB 앤티는 BB와 같다)
STREETS = ["프리플랍", "플랍", "턴", "리버"]


def base_of(style):
    """습관을 붙인 성향('피쉬 + 에이스 매그넷')의 기본 성향."""
    return next(s for s in BASE_STYLES if style.label.split(" + ")[0] == s.label)


def group_of(base) -> str | None:
    """기본 성향이 속한 분류 키(REC, REG). 어디에도 없으면 None."""
    return next((k for k in ("REC", "REG") if base in GROUPS[k][1]), None)


def readable(actions: list[str], names: list[str]) -> tuple[list[dict], dict]:
    """PHH 액션을 스트리트별 줄로 바꾼다. (스트리트 목록 [{street, board, acts: [{seat, text}]}], 공개된 핸드)."""
    streets, shown, bets = [], {}, {0: SB, 1: BB}
    current = {"street": STREETS[0], "board": [], "acts": []}
    for a in actions:
        parts = a.split()
        if parts[0] == "d":
            if parts[1] == "db":
                streets.append(current)
                cards = [parts[2][i:i + 2] for i in range(0, len(parts[2]), 2)]
                current = {"street": STREETS[len(streets)], "board": cards, "acts": []}
                bets = {}
            continue
        i, op = int(parts[0][1:]) - 1, parts[1]
        top = max(bets.values(), default=0)
        if op == "f":
            text = "폴드"
        elif op == "cc":
            text = f"콜 {top / BB:g}" if top > bets.get(i, 0) else "체크"
            bets[i] = top
        elif op == "cbr":
            to = int(parts[2])
            text = (f"레이즈 {to / BB:g}" if top else f"벳 {to / BB:g}")
            bets[i] = to
        elif op == "sm":
            shown[names[i]] = [parts[2][k:k + 2] for k in range(0, len(parts[2]), 2)] if len(parts) > 2 else []
            continue
        else:
            continue
        current["acts"].append({"seat": names[i], "text": text})
    streets.append(current)
    return streets, shown


def make_tag_quiz(seed: int | None = None) -> dict:
    """성향 봇 SIZE명이 HANDS판을 친 기록과, 맞힐 자리(target)의 성향."""
    rng = random.Random(seed)
    styles = [random_style(rng) for _ in range(SIZE)]
    bots = [StyleBot(s, rng) for s in styles]
    target = rng.randrange(SIZE)
    hands, stats = [], {"hands": 0, "vpip": 0, "pfr": 0, "showdowns": 0, "bets": 0, "calls": 0}
    for k in range(HANDS):
        order = [(k + i) % SIZE for i in range(SIZE)]  # 포지션 순서(SB, BB, …, 버튼)마다 앉은 좌석
        names = [position(i, SIZE) for i in range(SIZE)]
        _, hh = play_hand([bots[j] for j in order], (START_BB * BB,) * SIZE, SB, BB, BB, rng, names=names)
        streets, shown = readable(list(hh.actions), names)
        me = names[order.index(target)]
        mine = [(s["street"], a["text"]) for s in streets for a in s["acts"] if a["seat"] == me]
        pre = [t for st, t in mine if st == "프리플랍"]
        stats["hands"] += 1
        stats["vpip"] += any(t.startswith(("콜", "레이즈")) for t in pre)
        stats["pfr"] += any(t.startswith("레이즈") for t in pre)
        stats["showdowns"] += me in shown
        stats["bets"] += sum(t.startswith(("벳", "레이즈")) for st, t in mine if st != "프리플랍")
        stats["calls"] += sum(t.startswith("콜") for st, t in mine if st != "프리플랍")
        hands.append({"target": me, "streets": streets, "shown": shown})
    style = styles[target]
    group = group_of(base_of(style))
    return {
        "hands": hands, "size": SIZE, "start": START_BB,
        "groups": [{"key": k, "label": GROUPS[k][0]} for k in ("REC", "REG")],
        "styles": [{"label": s.label, "group": group_of(s)} for s in BASE_STYLES if s.weight > 0],
        "answer": {"label": style.label, "base": base_of(style).label, "group": group,
                   "group_label": GROUPS[group][0] if group else None, "stats": stats},
    }
