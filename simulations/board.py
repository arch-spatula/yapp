"""보드 텍스처와, 보드 위에서 레인지끼리 누가 유리한지(에퀴티·메이드 핸드 비율).

보드 칸은 'As'(정확), 'A?'(무늬 모름), '?s'(숫자 모름), '??'(모름)로 받는다. 모르는 부분은 남은 카드에서 무작위로 채워
몬테카를로로 센다. 레인지는 핸드 클래스('AKs') → 비중이다.
"""

import random
from collections import Counter

from pokerkit import Card, StandardHighHand

from bots.ranges import GRID

RANKS = "AKQJT98765432"
SUITS = "shdc"
DECK = [r + s for r in RANKS for s in SUITS]
CARDS = {c: next(iter(Card.parse(c))) for c in DECK}
HANDS = [hand for row in GRID for hand in row]
RANK_NAMES = {"A": "A", "K": "K", "Q": "Q", "J": "J", "T": "10"}
# 보드 위 핸드 분류(강한 쪽부터): 화면 이름
CATEGORIES = {"strong": "투페어 이상", "top": "탑페어·오버페어", "pair": "약한 페어", "draw": "드로우", "air": "노메이드"}
RANGE_ADV = 1.2  # 레인지 에퀴티가 가장 센 상대의 이 배 이상이면 레인지 어드밴티지(헤즈업이면 약 55% 대 45%)
NUT_ADV = 1.5  # 넛츠급(투페어 이상) 비율이 상대의 이 배 이상이면 넛 어드밴티지
NUT_GAP = 3  # 넛츠급 비율 차이가 이 %p보다 작으면 넛 어드밴티지로 보지 않는다(2% 대 1%처럼 둘 다 거의 없을 때)


def parse_board(text: str) -> list[str]:
    """'As,K?,??' → ['As', 'K?', '??']. 맞지 않는 칸은 버리고 다섯 칸까지만 받는다."""
    slots = []
    for token in text.split(","):
        token = token.strip()
        if len(token) == 2 and (token[0] in RANKS or token[0] == "?") and (token[1] in SUITS or token[1] == "?"):
            slots.append(token)
    exact = [s for s in slots if "?" not in s]
    return slots[:5] if len(exact) == len(set(exact)) else []


def rank_value(rank: str) -> int:
    return 14 - RANKS.index(rank)


def texture(slots: list[str]) -> list[str]:
    """보드 텍스처 설명. 아는 부분으로만 판단한다."""
    if len(slots) < 3:
        return []
    ranks = [s[0] for s in slots if s[0] != "?"]
    suits = [s[1] for s in slots if s[1] != "?"]
    labels = []
    if ranks:
        high = max(ranks, key=rank_value)
        labels.append(f"{RANK_NAMES.get(high, high)} 하이")
    counts = Counter(ranks).most_common()
    if counts and counts[0][1] >= 3:
        labels.append("트립스 보드")
    elif counts and counts[0][1] == 2:
        labels.append("페어드")
    top_suit = Counter(suits).most_common(1)[0][1] if suits else 0
    if top_suit >= 3:
        labels.append("모노톤" if len(slots) == 3 and len(suits) == 3 else "플러시 가능")
    elif top_suit == 2:
        labels.append("투톤 (플러시 드로우)")
    elif len(suits) == len(slots):
        labels.append("레인보우")
    values = sorted({rank_value(r) for r in ranks} | ({1} if "A" in ranks else set()))
    best = max((sum(1 for v in values if low <= v <= low + 4) for low in range(1, 11)), default=0)
    plain = sorted({rank_value(r) for r in ranks})  # 반쯤 연결은 A를 1로 치지 않는다(A-2 같은 휠 조각은 드라이로 본다)
    near = any(b - a <= 2 for a, b in zip(plain, plain[1:]))
    if best >= 3:
        labels.append("연결됨 (스트레이트 가능)")
    elif near:
        best = 2
        labels.append("반쯤 연결 (스트레이트 드로우)")
    else:
        labels.append("끊김")
    wet = top_suit >= 2 or best >= 3 or (near and top_suit >= 2)
    labels.append("웻" if wet else "드라이")
    if "?" in "".join(slots):
        labels.append("모르는 칸은 무작위")
    return labels


def category(hole: list[str], board: list[str]) -> str:
    """보드 위에서 hole의 분류(CATEGORIES 키). board는 3~5장."""
    label = StandardHighHand.from_game([CARDS[c] for c in hole], [CARDS[c] for c in board]).entry.label.name
    if label in ("STRAIGHT", "FLUSH", "FULL_HOUSE", "FOUR_OF_A_KIND", "STRAIGHT_FLUSH"):
        return "strong"
    board_ranks = [c[0] for c in board]
    h1, h2 = hole[0][0], hole[1][0]
    top = max(board_ranks, key=rank_value)
    if h1 == h2:
        if h1 in board_ranks:
            return "strong"  # 셋
        return "top" if rank_value(h1) > rank_value(top) else "pair"
    hits = [h for h in (h1, h2) if h in board_ranks]
    if len(hits) == 2 or any(board_ranks.count(h) >= 2 for h in hits):
        return "strong"  # 투페어(두 장 모두 맞음) 또는 트립스
    if hits:
        return "top" if top in hits else "pair"
    if len(board) < 5:
        suits = Counter(c[1] for c in hole + board)
        if any(n >= 4 and s in (hole[0][1], hole[1][1]) for s, n in suits.items()):
            return "draw"  # 플러시 드로우
        values = {rank_value(c[0]) for c in hole + board} | ({1} if "A" in (h1, h2, *board_ranks) else set())
        mine = {rank_value(h1), rank_value(h2)} | ({1} if "A" in (h1, h2) else set())
        for low in range(1, 11):
            window = set(range(low, low + 5))
            if len(window & values) >= 4 and window & mine:
                return "draw"  # 스트레이트 드로우(양쪽·거트샷)
    return "air"


def concrete(hand: str, used: set[str]) -> list[str] | None:
    pairs = cards_of(hand, used)
    return random.choice(pairs) if pairs else None


def fill(slots: list[str], used: set[str]) -> list[str] | None:
    """모르는 부분을 채운 보드. 정확한 카드는 used에 이미 있다."""
    board = []
    for slot in slots:
        if "?" not in slot:
            board.append(slot)
            continue
        choices = [c for c in DECK if c not in used and (slot[0] == "?" or c[0] == slot[0]) and (slot[1] == "?" or c[1] == slot[1])]
        if not choices:
            return None
        card = random.choice(choices)
        used.add(card)
        board.append(card)
    return board


def analyze(ranges: dict[str, dict[str, float]], slots: list[str], samples: int = 1500, seed: int = 0) -> dict:
    """자리마다 에퀴티와 보드 위 분류 비율(%), 그리고 보드를 다 알면 핸드 클래스별 분류 비율."""
    rng_state = random.getstate()
    random.seed(seed)
    names = [n for n, r in ranges.items() if any(r.values())]
    pools = {n: ([h for h, w in ranges[n].items() if w], [w for w in ranges[n].values() if w]) for n in names}  # 클래스나 콤보 키
    wins = dict.fromkeys(names, 0.0)
    cats = {n: Counter() for n in names}
    done = 0
    exact = [s for s in slots if "?" not in s]
    for _ in range(samples * 3):
        if done >= samples:
            break
        used = set(exact)
        board = fill(slots, used)
        if board is None:
            continue
        holes = {}
        for n in names:
            hands, weights = pools[n]
            for _ in range(20):
                hole = concrete(random.choices(hands, weights)[0], used)
                if hole:
                    break
            if not hole:
                break
            holes[n] = hole
            used |= set(hole)
        if len(holes) < len(names):
            continue
        runout = board + random.sample([c for c in DECK if c not in used], 5 - len(board))
        strength = {n: StandardHighHand.from_game([CARDS[c] for c in h], [CARDS[c] for c in runout]) for n, h in holes.items()}
        best = max(strength.values())
        winners = [n for n, s in strength.items() if s == best]
        for n in winners:
            wins[n] += 1 / len(winners)
        for n, h in holes.items():
            cats[n][category(h, board)] += 1
        done += 1
    random.setstate(rng_state)
    players = {n: {"equity": round(100 * wins[n] / done, 1) if done else 0,
                   "categories": {k: round(100 * cats[n][k] / done, 1) if done else 0 for k in CATEGORIES}} for n in names}
    classes = {}
    if slots and len(exact) == len(slots):  # 보드를 다 알면 핸드 클래스마다 분류 비율을 정확히 센다
        for hand in HANDS:
            counts = Counter(category(p, exact) for p in combos_of(hand, set(exact)))
            total = sum(counts.values())
            if total:
                classes[hand] = {k: round(v / total, 2) for k, v in counts.items()}
    return {"players": players, "classes": classes, "samples": done}


def advantage(players: dict, me: str) -> dict | None:
    """analyze()의 players에서 me와 가장 센 상대의 레인지 어드밴티지·넛 어드밴티지('me', 'opp', None)와 자리별 수치.
    넛츠급은 보드 위 분류 '투페어 이상'으로 센다."""
    if me not in players or len(players) < 2:
        return None
    nuts = {n: p["categories"]["strong"] for n, p in players.items()}
    opps = [n for n in players if n != me]
    eq, opp_eq = players[me]["equity"], max(players[n]["equity"] for n in opps)
    nut, opp_nut = nuts[me], max(nuts[n] for n in opps)

    def side(a, b, ratio, gap=0.0):
        return "me" if a >= ratio * b and a - b >= gap else "opp" if b >= ratio * a and b - a >= gap else None
    return {"range": side(eq, opp_eq, RANGE_ADV), "nut": side(nut, opp_nut, NUT_ADV, NUT_GAP),
            "players": [{"name": n, "equity": p["equity"], "nuts": nuts[n]} for n, p in players.items()]}


def is_combo(text: str) -> bool:
    """'AhKh'처럼 무늬까지 정한 두 장."""
    return (len(text) == 4 and text[0] in RANKS and text[2] in RANKS and text[1] in SUITS and text[3] in SUITS
            and text[:2] != text[2:])


def combo_class(text: str) -> str:
    """'KhAh' → 'AKs', 'Td9c' → 'T9o', '7s7d' → '77'."""
    a, b = sorted([text[:2], text[2:]], key=lambda c: RANKS.index(c[0]))
    if a[0] == b[0]:
        return a[0] + b[0]
    return a[0] + b[0] + ("s" if a[1] == b[1] else "o")


def cards_of(key: str, used: set[str]) -> list[list[str]]:
    """레인지 키('AKs' 클래스나 'AhKh' 콤보)의 콤보들. used와 겹치는 콤보는 뺀다."""
    if is_combo(key):
        pair = [key[:2], key[2:]]
        return [] if used & set(pair) else [pair]
    return combos_of(key, used)


def combos_of(hand: str, used: set[str]) -> list[list[str]]:
    r1, r2 = hand[0], hand[1]
    if len(hand) == 2:
        pairs = [[r1 + a, r2 + b] for i, a in enumerate(SUITS) for b in SUITS[i + 1:]]
    elif hand[2] == "s":
        pairs = [[r1 + s, r2 + s] for s in SUITS]
    else:
        pairs = [[r1 + a, r2 + b] for a in SUITS for b in SUITS if a != b]
    return [p for p in pairs if not used & set(p)]
