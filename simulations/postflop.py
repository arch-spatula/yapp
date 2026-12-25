"""포스트플랍(플랍·턴·리버) 액션 트리와, 행동할 자리의 핸드별 EV로 정한 벳·체크(콜·폴드) 추천.

모델(가정값이 많은 한 걸음 계산이고 솔버가 아니다):
- 체크 EV = 에퀴티 × 팟 × 실현율, 콜 EV = 에퀴티 × (팟 + 콜) × 실현율 − 콜, 폴드 = 0.
- 벳·레이즈 EV = 모두 폴드 확률 × 팟 + (1 − 모두 폴드) × (계속하는 레인지에 대한 에퀴티 × 콜받은 팟 × 실현율 − 낸 돈).
  상대는 내 레인지(상대가 보는 레인지)에 대한 에퀴티가 받은 팟 오즈(콜 / (팟 + 낸 돈 + 콜)) 이상인 핸드로 계속하고,
  그 폭을 상대 읽음(프리플랍 디펜스 폭)으로 넓히거나 좁힌다(에퀴티 높은 핸드부터). 상대의 다시 레이즈는 보지 않는다.
- 여러 명이면 에퀴티는 상대마다의 헤즈업 에퀴티를 곱하고, 폴드 확률은 상대마다 따로 곱한다.
- 액션 빈도는 EV 차이에 따라 섞는다(MIX). 한 액션만 고르면 체크 레인지에 강한 핸드가 하나도 남지 않아 상대가 지나치게 이용한다.
- 블러프(계속하는 레인지에 대한 에퀴티 50% 미만)는 벳 가운데 콜하는 쪽의 팟 오즈만큼까지만 넣는다(EV 큰 순서).
- 실현율은 리버·올인 1, 그 밖에는 IP 0.9 · OOP 0.75. 카드 제거는 보드 카드만 본다(상대 핸드끼리는 보지 않는다).
- 성향(lean = (블러프 배율, 콜다운, 밸류 기준)): 그 자리의 블러프 빈도에 배율을 곱하고, 밸류 기준이 높으면 얇은 밸류
  (지금 에퀴티 THIN_VALUE 미만) 벳을 그만큼 덜 건다(남는 몫은 체크·콜). 벳을 받을 때 콜다운이 +면 접을 몫의 그만큼을 콜로,
  −면 얇은 콜을 그만큼 접는다. 레인지를 좁힐 때와 내 벳에 상대가 계속하는 폭에 같이 쓰고, 상대가 더 접으면(콜다운 −)
  내 블러프 한도를 그만큼 늘린다. 기준은 (1, 0, 0).
"""

import math
from bisect import bisect_left, bisect_right
from dataclasses import dataclass, field
from functools import lru_cache

from simulations.board import DECK, cards_of, combo_class, is_combo

STREETS = ["플랍", "턴", "리버"]
BET_SIZES = [20, 25, 33, 50, 66, 75, 100, 120, 150]  # 팟 대비 %
REALIZATION = {"IP": 0.9, "OOP": 0.75}
MIX = 0.1  # 두 액션의 EV 차이가 팟의 이만큼이면 약 73:27로 섞는다(시그모이드, 가정). 순수 전략은 레인지를 너무 갈라 놓는다.
ROUNDS = 2  # 벳 레인지와 상대 대응을 이만큼 주고받아 맞춘다
RIVER_SHIFT = 17  # 플랍 런아웃: 남은 카드 i를 턴, i+RIVER_SHIFT를 리버로 짝지어 센다(턴은 남은 리버 카드 전부, 리버는 그대로)
VALUES = {r: 14 - i for i, r in enumerate("AKQJT98765432")}


# ── 핸드 세기 ──────────────────────────────────────────────────────────────

def _straight(values: set[int]) -> int:
    if 14 in values:
        values = values | {1}
    for high in range(14, 4, -1):
        if all(v in values for v in range(high - 4, high + 1)):
            return high
    return 0


def _pack(kind: int, kickers) -> int:
    score = kind
    for k in list(kickers)[:5]:
        score = score * 16 + k
    return score * 16 ** (5 - min(len(kickers), 5))


def score(cards) -> int:
    """5~7장 가운데 가장 좋은 5장의 세기(클수록 강하다)."""
    counts: dict[int, int] = {}
    suits: dict[str, list[int]] = {}
    for c in cards:
        v = VALUES[c[0]]
        counts[v] = counts.get(v, 0) + 1
        suits.setdefault(c[1], []).append(v)
    flush = next((vs for vs in suits.values() if len(vs) >= 5), None)
    if flush and (high := _straight(set(flush))):
        return _pack(8, [high])
    groups = sorted(counts.items(), key=lambda x: (x[1], x[0]), reverse=True)
    if groups[0][1] == 4:
        return _pack(7, [groups[0][0], max(v for v in counts if v != groups[0][0])])
    if groups[0][1] == 3 and len(groups) > 1 and groups[1][1] >= 2:
        return _pack(6, [groups[0][0], groups[1][0]])
    if flush:
        return _pack(5, sorted(flush, reverse=True))
    if high := _straight(set(counts)):
        return _pack(4, [high])
    singles = sorted((v for v in counts if counts[v] == 1), reverse=True)
    if groups[0][1] == 3:
        return _pack(3, [groups[0][0]] + singles)
    pairs = sorted((v for v in counts if counts[v] == 2), reverse=True)
    if len(pairs) >= 2:
        rest = sorted((v for v in counts if v not in pairs[:2]), reverse=True)
        return _pack(2, pairs[:2] + rest[:1])
    if pairs:
        return _pack(1, pairs + singles)
    return _pack(0, singles)


class Runouts:
    """보드에서 남은 카드를 채운 경우들과, 경우마다 콤보 세기(필요할 때 센다)."""

    def __init__(self, board: tuple[str, ...]):
        self.board = list(board)
        left = [c for c in DECK if c not in board]
        need = 5 - len(board)
        if need == 0:
            self.runs = [()]
        elif need == 1:
            self.runs = [(c,) for c in left]
        else:
            # 990여 가지를 다 세면 너무 느려서 남은 카드 수만큼만 센다. 무작위로 뽑으면 어떤 랭크가 많이 나와
            # 아웃츠가 부풀 수 있으므로(J 것샷이 2배로 맞는 등), 카드마다 턴과 리버에 정확히 한 번씩 나오게 짝짓는다
            self.runs = [(c, left[(i + RIVER_SHIFT) % len(left)]) for i, c in enumerate(left)]
        self.sets = [set(r) for r in self.runs]
        self.memo = [dict() for _ in self.runs]

    def score(self, i: int, combo: tuple[str, str]) -> int:
        memo = self.memo[i]
        if combo not in memo:
            memo[combo] = score(self.board + list(self.runs[i]) + list(combo))
        return memo[combo]


@lru_cache(maxsize=16)
def runouts(board: tuple[str, ...]) -> Runouts:
    return Runouts(board)


def expand(rng: dict[str, float], board) -> list[tuple[str, tuple[str, str], float]]:
    """레인지 → (클래스, 콤보, 비중) 목록. 키는 클래스('AKs')나 무늬까지 정한 콤보('AhKh')다. 보드와 겹치는 콤보는 뺀다."""
    used = set(board)
    return [(combo_class(h) if is_combo(h) else h, tuple(c), w) for h, w in rng.items() if w > 0 for c in cards_of(h, used)]


def versus(mine, theirs, R: Runouts) -> dict[str, float]:
    """mine의 클래스마다 theirs(콤보 목록)에 대한 에퀴티(쇼다운까지)."""
    acc: dict[str, float] = {}
    cnt: dict[str, float] = {}
    for i, run in enumerate(R.runs):
        rs = R.sets[i]
        pairs = sorted((R.score(i, c), w) for _, c, w in theirs if w > 0 and c[0] not in rs and c[1] not in rs)
        if not pairs:
            continue
        keys = [s for s, _ in pairs]
        cum = [0.0]
        for _, w in pairs:
            cum.append(cum[-1] + w)
        total = cum[-1]
        for h, c, w in mine:
            if c[0] in rs or c[1] in rs:
                continue
            s = R.score(i, c)
            lo, hi = bisect_left(keys, s), bisect_right(keys, s)
            acc[h] = acc.get(h, 0.0) + w * (cum[lo] + (cum[hi] - cum[lo]) / 2) / total
            cnt[h] = cnt.get(h, 0.0) + w
    return {h: acc[h] / cnt[h] for h in acc}


# ── 베팅 진행 ──────────────────────────────────────────────────────────────

@dataclass
class Post:
    """포스트플랍 상태. bets는 이번 스트리트에 낸 칩, left는 뒤에 남은 칩."""
    order: list[str]  # 포스트플랍 행동 순서(살아 있는 자리)
    left: dict[str, float]
    pot: float
    street: int = 0
    bets: dict[str, float] = field(default_factory=dict)
    to_call: float = 0.0
    last_raise: float = 1.0
    acted: set = field(default_factory=set)
    folded: set = field(default_factory=set)

    def alive(self):
        return [n for n in self.order if n not in self.folded]

    def can_act(self, name):
        return name not in self.folded and self.left[name] > 0


def amount(x: float) -> float:
    return round(x, 1)


def options(p: Post, actor: str) -> list[dict]:
    """f 폴드, x 체크, c 콜, b<금액> 벳·레이즈(이번 스트리트 합계), a 올인."""
    bet, left = p.bets.get(actor, 0.0), p.left[actor]
    most = bet + left  # 이번 스트리트에 낼 수 있는 최대(올인)
    result = []
    facing = p.to_call > bet
    if facing:
        result.append({"token": "f", "label": "폴드", "kind": "fold"})
        call = min(p.to_call, most)
        result.append({"token": "c", "label": f"콜 {call - bet:g}" + (" (올인)" if call == most else ""), "kind": "passive", "to": call})
    else:
        result.append({"token": "x", "label": "체크", "kind": "passive", "to": bet})
    others = [n for n in p.alive() if n != actor and p.left[n] > 0]
    if most > p.to_call and others:
        low = p.to_call + max(p.last_raise, 1.0)  # 최소 벳 1BB, 최소 레이즈는 직전 증가분
        name = "레이즈" if p.to_call else "벳"
        seen = set()
        for pct in BET_SIZES:
            # 팟 비율: 벳은 팟 × %, 레이즈는 콜한 뒤 팟 × %만큼 더 올린다
            to = amount(p.to_call + pct / 100 * (p.pot + p.to_call - bet))
            if low <= to < most and to not in seen:
                seen.add(to)
                result.append({"token": f"b{to:g}", "label": f"{name} {pct}% {to - bet:g}", "kind": "aggr", "to": to, "pct": pct})
        result.append({"token": "a", "label": f"올인 {left:g}", "kind": "aggr", "to": most, "pct": None})
    return result


def custom_option(p: Post, actor: str, token: str) -> dict | None:
    """직접 넣은 금액('b12.5' = 이번 스트리트 합계 12.5BB)이 맞으면 그 옵션."""
    try:
        to = amount(float(token[1:]))
    except ValueError:
        return None
    bet, left = p.bets.get(actor, 0.0), p.left[actor]
    low = p.to_call + max(p.last_raise, 1.0)
    if not (low <= to < bet + left) or not [n for n in p.alive() if n != actor and p.left[n] > 0]:
        return None
    return {"token": f"b{to:g}", "label": f"{'레이즈' if p.to_call else '벳'} {to - bet:g}", "kind": "aggr", "to": to, "pct": None}


def play(p: Post, tokens: list[str], exact: int, observe=None) -> tuple[list[dict], str | None, str]:
    """토큰을 따라 진행한다. exact는 정확히 고른 보드 카드 수. (지나온 액션, 행동할 자리, 멈춘 까닭)."""
    history, turn = [], 0
    while True:
        alive = p.alive()
        if len(alive) == 1:
            return history, None, f"{alive[0]}이(가) 팟 {p.pot:g}BB를 가져갑니다"
        waiting = [n for n in alive if p.left[n] > 0 and (n not in p.acted or p.bets.get(n, 0.0) < p.to_call)]
        movers = [n for n in alive if p.left[n] > 0]
        if not waiting or (len(movers) == 1 and p.bets.get(movers[0], 0.0) >= p.to_call):
            # 스트리트가 끝났다(칩이 남은 사람이 혼자고 낼 돈이 없으면 할 결정이 없다: 상대가 모두 올인)
            if len(movers) <= 1 or p.street == 2:
                return history, None, f"쇼다운 · 팟 {p.pot:g}BB"
            p.street += 1
            p.bets, p.to_call, p.last_raise, p.acted = {}, 0.0, 1.0, set()
            turn = 0
            continue
        if exact < 3 + p.street:
            return history, None, f"{STREETS[p.street]} 카드를 정확히 고르면 {STREETS[p.street]} 액션을 고를 수 있습니다"
        while p.order[turn] not in waiting:
            turn = (turn + 1) % len(p.order)
        actor = p.order[turn]
        if len(history) >= len(tokens):
            return history, actor, ""
        token = tokens[len(history)]
        choices = {o["token"]: o for o in options(p, actor)}
        choice = choices.get(token) or (custom_option(p, actor, token) if token.startswith("b") else None)
        if choice is None:
            return history, actor, ""
        if observe:
            observe(p, actor, choice)
        bet = p.bets.get(actor, 0.0)
        if choice["kind"] == "fold":
            p.folded.add(actor)
        else:
            to = choice["to"]
            if to > p.to_call:
                p.last_raise = max(to - p.to_call, p.last_raise)
                p.to_call = to
                p.acted = set()
            p.pot = amount(p.pot + to - bet)
            p.left[actor] = amount(p.left[actor] - (to - bet))
            p.bets[actor] = to
        p.acted.add(actor)
        turn = (turn + 1) % len(p.order)
        history.append({"seat": actor, "token": choice["token"], "label": choice["label"], "street": STREETS[p.street]})


# ── 행동할 자리의 전략 ────────────────────────────────────────────────────

def continuing(theirs, strength: dict[str, float], keep: float) -> list:
    """theirs 가운데 strength가 높은 클래스부터 비중 keep(0~1)만큼만 남긴 콤보 목록."""
    by_class: dict[str, float] = {}
    for h, _, w in theirs:
        by_class[h] = by_class.get(h, 0.0) + w
    budget = keep * sum(by_class.values())
    share = {}
    for h in sorted(by_class, key=lambda h: strength.get(h, 0.0), reverse=True):
        take = min(1.0, budget / by_class[h]) if by_class[h] else 0.0
        share[h] = max(take, 0.0)
        budget -= by_class[h] * share[h]
    return [(h, c, w * share[h]) for h, c, w in theirs if share[h] > 0]


NO_LEAN = (1.0, 0.0, 0.0)
THIN_VALUE = 0.65  # 지금 상대 레인지에 대한 에퀴티가 이보다 낮은 밸류 벳·콜을 '얇다'고 본다(밸류 기준·콜다운 −가 덜 한다)


def lean(strategy: dict, bluff: set, facing: bool, style: tuple, equity: dict) -> dict:
    """모델 전략(클래스 → (공격, 수동))을 성향 style(블러프 배율, 콜다운, 밸류 기준)로 기울인다. equity는 지금 에퀴티."""
    if style == NO_LEAN:
        return strategy
    factor, sticky, strict = style
    out = {}
    for h, (a, q) in strategy.items():
        thin = equity.get(h, 1.0) < THIN_VALUE
        if h in bluff:
            new = min(1.0, a * factor)
            if not facing:  # 체크할 수 있으면 덜 거는 몫은 체크(받을 때는 폴드)
                q = max(0.0, q + a - new)
        else:
            new = a * (1 - min(1.0, strict)) if thin and strict > 0 else a
            q += a - new  # 얇은 밸류를 덜 건 몫은 체크·콜
        a = new
        if facing and sticky > 0:
            q = min(1.0 - a, q + sticky * max(0.0, 1.0 - a - q))
        elif facing and sticky < 0 and thin:
            q *= 1 + sticky
        out[h] = (round(a, 2), round(q, 2))
    return out


def sigmoid(x: float) -> float:
    return 1 / (1 + math.exp(-max(-50.0, min(50.0, x))))


def product(eqs: list[dict[str, float]], hands) -> dict[str, float]:
    result = {}
    for h in hands:
        value = 1.0
        for e in eqs:
            value *= e.get(h, 0.5)
        result[h] = value
    return result


@lru_cache(maxsize=64)
def decide(board: tuple, pot: float, actor: str, my_bet: float, my_left: float, ip: bool,
           mine: tuple, public: tuple, opponents: tuple, sizes: tuple, pressure: tuple = ()) -> dict:
    """행동할 자리의 전략.

    mine은 평가할 핸드(들고 있다고 정했으면 그 핸드, 아니면 모델 레인지), public은 상대가 보는 내 레인지,
    opponents는 (이름, 레인지, 이번 스트리트 낸 칩, 남은 칩, 읽음 배율, 콜다운), sizes는 고려할 벳·레이즈 합계 금액이다.
    pressure는 ICM 리스크 프리미엄(내 것, 그다음 opponents 순서). 잃는 칩의 가치가 얻는 칩의 몇 배인지라서,
    EV에서 잃는 쪽에 곱한다(칩 EV면 1). 비어 있으면 모두 1이다.
    돌려주는 값: sizes마다 {strategy: 클래스 → (공격, 수동), bluff, ev: 클래스 → (공격 EV, 수동 EV), total}.
    """
    R = runouts(board)
    mine_c, public_c = expand(dict(mine), board), expand(dict(public), board)
    hands = sorted({h for h, _, _ in mine_c})
    to_call = max([my_bet] + [o[2] for o in opponents])
    facing = to_call > my_bet
    river = len(board) == 5
    realize = 1.0 if river else REALIZATION["IP" if ip else "OOP"]
    opp = [(name, expand(dict(rng), board), bet, left, width, sticky) for name, rng, bet, left, width, sticky in opponents]
    mine_b = pressure[0] if pressure else 1.0
    opp_b = {o[0]: (pressure[i + 1] if pressure else 1.0) for i, o in enumerate(opponents)}
    now = product([versus(mine_c, theirs, R) for _, theirs, _, _, _, _ in opp], hands)  # 지금 레인지들에 대한 에퀴티
    call_amt = min(to_call, my_bet + my_left) - my_bet
    shove = 1.0 if call_amt == my_left else realize

    def call_ev(eq):  # 이기면 팟을 얻고, 지면 콜한 칩을 잃는다(잃는 쪽에 ICM 프리미엄). 칩 EV로는 eq·(팟+콜)−콜과 같다
        c = eq * shove
        return c * pot - mine_b * (1 - c) * call_amt

    if facing:
        passive = {h: call_ev(now[h]) for h in hands}
    else:
        passive = {h: now[h] * pot * realize for h in hands}
    pub_hands = sorted({h for h, _, _ in public_c})
    pub_now = product([versus(public_c, theirs, R) for _, theirs, _, _, _, _ in opp], pub_hands)
    pub_passive = ({h: call_ev(pub_now[h]) for h in pub_hands}
                   if facing else {h: pub_now[h] * pot * realize for h in pub_hands})

    def respond(to, bet_range):
        """bet_range로 to까지 올리면 상대마다 계속하는 레인지. (계속 레인지들, 모두 폴드 확률, 콜로 더해질 칩, 팟 오즈)."""
        risk = min(to, my_bet + my_left) - my_bet
        fold_all, added, odds_all, conts = 1.0, 0.0, [], []
        for name, theirs, bet, left, width, sticky in opp:
            if left <= 0:  # 이미 올인한 자리는 그대로 남는다
                conts.append(theirs)
                continue
            need = min(to, bet + left) - bet
            b = opp_b[name]  # 상대의 ICM 프리미엄: 잃을 칩이 b배 무거우니 콜에 필요한 에퀴티가 오른다
            odds = b * need / (pot + risk + b * need)  # 상대가 콜하는 데 필요한 에퀴티
            strength = versus(theirs, bet_range, R)  # 상대 핸드가 내 벳 레인지에 대해 얼마나 강한지
            weight = {}
            for h, _, w in theirs:
                weight[h] = weight.get(h, 0.0) + w
            total = sum(weight.values())
            good = sum(w for h, w in weight.items() if strength.get(h, 0.0) >= odds)
            keep = min(1.0, good / total * width) if total else 0.0
            if sticky > 0:  # 콜다운 +: 접을 핸드 가운데 이만큼은 따라온다
                keep += sticky * (1 - keep)
            elif sticky < 0 and total:  # 콜다운 −: 따라올 핸드 가운데 얇은 것(THIN_VALUE 미만)만 이만큼 더 접는다
                thin = sum(w for h, w in weight.items() if odds <= strength.get(h, 0.0) < THIN_VALUE)
                keep = max(0.0, keep + sticky * min(keep, thin / total * width))
            fold_all *= 1 - keep
            added += keep * need
            odds_all.append(odds)
            conts.append(continuing(theirs, strength, keep) if keep > 0 else None)
        return conts, fold_all, added, max(odds_all, default=0.0)

    overfold = 1 / (1 + min([0.0] + [o[5] for o in opp]))  # 상대가 더 접으면(콜다운 −) 블러프 한도를 그만큼 늘린다

    def pick(cs, hands, passive, to, answer, allowed=None):
        """cs의 클래스마다 벳·레이즈 EV와 전략(블러프는 팟 오즈만큼까지, EV 큰 순서).
        allowed가 있으면 블러프 빈도를 레인지 전체에서 정한 값(클래스마다)으로 쓴다: 핸드 하나만 들고 계산할 때
        블러프 몫은 그 핸드가 아니라 상대가 보는 레인지 전체의 밸류 벳에서 나오기 때문이다."""
        conts, fold_all, added, ratio = answer
        risk = min(to, my_bet + my_left) - my_bet
        combos = {h: sum(1 for x, _, _ in cs if x == h) for h in hands}
        # 계속하는 상대의 레인지에 대한 에퀴티. 모두 폴드하면 밸류·블러프는 지금 레인지들에 대한 에퀴티로 가른다.
        live = [c for c in conts if c is not None] or [theirs for _, theirs, _, _, _, _ in opp]
        called = product([versus(cs, c, R) for c in live], hands)
        called_pot = pot + risk + (added / (1 - fold_all) if fold_all < 1 else 0.0)
        r = 1.0 if risk >= my_left or river else realize
        # 콜받으면 c 확률로 called_pot을 가져가고, 아니면 건 칩을 잃는다(잃는 쪽에 ICM 프리미엄)
        aggr = {h: fold_all * pot + (1 - fold_all) * (called[h] * r * (called_pot - risk) - mine_b * (1 - called[h] * r) * risk)
                for h in hands}
        base = {h: max(passive[h], 0.0) if facing else passive[h] for h in hands}
        raw = {h: sigmoid((aggr[h] - base[h]) / (MIX * pot)) for h in hands}
        value = [h for h in hands if called[h] >= 0.5]
        freq = {h: raw[h] for h in value}
        budget = overfold * ratio / (1 - ratio) * sum(combos[h] * freq[h] for h in value) if ratio < 1 else 0.0  # 블러프 / (밸류 + 블러프) ≤ ratio
        bluff = set()
        if allowed is not None:
            budget = 0.0
            for h in hands:
                if called[h] < 0.5 and allowed.get(h, 0.0) > 0:
                    freq[h] = min(raw[h], allowed[h])
                    bluff.add(h)
        for h in sorted((h for h in hands if called[h] < 0.5), key=lambda h: aggr[h] - base[h], reverse=True):
            if budget <= 0 or raw[h] < 0.05:
                break
            freq[h] = min(raw[h], budget / combos[h])
            budget -= combos[h] * freq[h]
            bluff.add(h)
        strategy, total = {}, 0.0
        for h in hands:
            a = freq.get(h, 0.0)
            p = (1 - a) * (sigmoid(passive[h] / (MIX * pot)) if facing else 1.0)  # 받을 때는 콜과 폴드도 EV 차이로 섞는다
            strategy[h] = (round(a, 2), round(p, 2))
            total += combos[h] * (a * aggr[h] + p * passive[h])
        return {"strategy": strategy, "bluff": bluff, "total": total / max(sum(combos.values()), 1),
                "ev": {h: (round(aggr[h], 2), round(passive[h], 2)) for h in hands}}

    results = {}
    for to in sizes:
        # 상대는 내 벳 레인지에 맞춰 계속하고, 나는 그 대응에 맞춰 벳 레인지를 정한다. 몇 번 주고받아 맞춘다.
        # 한 번에 바꾸면 '넓게 벳 → 상대가 많이 콜 → 좁게 벳 → 상대가 다 폴드 → 넓게…'로 흔들리므로, 벳 빈도를 직전과 반씩 섞는다
        bet_range, freq = public_c, dict.fromkeys(pub_hands, 1.0)
        for _ in range(ROUNDS):
            mine_public = pick(public_c, pub_hands, pub_passive, to, respond(to, bet_range))
            freq = {h: (freq[h] + mine_public["strategy"][h][0]) / 2 for h in pub_hands}
            narrowed = [(h, c, w * freq[h]) for h, c, w in public_c if freq[h] > 0.01]
            if not narrowed:
                break
            bet_range = narrowed
        answer = respond(to, bet_range)
        allowed = None
        if mine != public:  # 핸드를 정했으면 블러프 몫은 레인지 전체 기준
            whole = pick(public_c, pub_hands, pub_passive, to, answer)
            allowed = {h: whole["strategy"][h][0] for h in whole["bluff"]}
        results[to] = pick(mine_c, hands, passive, to, answer, allowed)
    if not sizes:  # 벳·레이즈를 할 수 없으면(상대가 모두 올인) 수동만
        strategy = {h: (0.0, 1.0 if (passive[h] > 0 or not facing) else 0.0) for h in hands}
        combos = {h: sum(1 for x, _, _ in mine_c if x == h) for h in hands}  # pick() 안의 combos와 같은 셈(여기서는 직접 센다)
        results[None] = {"strategy": strategy, "bluff": set(), "ev": {h: (None, round(passive[h], 2)) for h in hands},
                         "total": sum(combos[h] * max(passive[h], 0) for h in hands) / max(sum(combos.values()), 1)}
    for r in results.values():  # 레인지 유형 판정에 쓰는 핸드 강도(지금 상대 레인지들에 대한 에퀴티)
        r["equity"] = now
    return results


def frozen(rng: dict[str, float]) -> tuple:
    return tuple(sorted((h, round(w, 3)) for h, w in rng.items() if w > 0.001))


def node(p: Post, actor: str, board: list[str], public: dict, held: dict, widths: dict, sizes: list[float], bubble=None,
         leans: dict | None = None) -> dict:
    """p에서 actor가 고를 전략. public은 자리마다 모델 레인지, held는 들고 있다고 정한 핸드(그 자리에 대해 아는 것).
    bubble(p, me, opp)은 me가 opp와 맞설 때의 ICM 리스크 프리미엄(없으면 칩 EV). leans는 자리마다 성향(없으면 기준)."""
    alive = p.alive()
    leans = leans or {}
    opponents = tuple((n, frozen(held.get(n) or public[n]), p.bets.get(n, 0.0), p.left[n], widths[n], leans.get(n, NO_LEAN)[1])
                      for n in alive if n != actor)
    pressure = ()
    if bubble:  # 나는 가장 무거운 상대 기준, 상대마다는 나와 맞설 때 기준
        pressure = (max(bubble(p, actor, o[0]) for o in opponents),) + tuple(bubble(p, o[0], actor) for o in opponents)
    return decide(tuple(board[:3 + p.street]), p.pot, actor, p.bets.get(actor, 0.0), p.left[actor], actor == alive[-1],
                  frozen(held.get(actor) or public[actor]), frozen(public[actor]), opponents, tuple(sizes), pressure)


def replay(start: Post, tokens: list[str], board: list[str], exact: int, ranges: dict, held: dict, widths: dict, bubble=None,
           leans: dict | None = None):
    """토큰을 따라가며 자리마다 고른 액션의 모델 빈도(성향 leans로 기울인)를 곱해 레인지를 좁힌다.
    (상태, 지나온 액션, 행동할 자리, 멈춘 까닭, 레인지)."""
    public = {n: dict(r) for n, r in ranges.items()}
    leans = leans or {}

    def observe(p: Post, actor: str, choice: dict):
        if choice["kind"] == "fold":
            return
        if choice["kind"] == "aggr":
            result = node(p, actor, board, public, {}, widths, [choice["to"]], bubble, leans)[choice["to"]]
            part = 0
        else:
            result = best(node(p, actor, board, public, {}, widths, sizes_of(p, actor), bubble, leans))
            part = 1
        strategy = lean(result["strategy"], result["bluff"], p.to_call > p.bets.get(actor, 0.0), leans.get(actor, NO_LEAN), result["equity"])
        freq = {h: f[part] for h, f in strategy.items()}
        if any(freq.values()):
            public[actor] = {h: w * freq.get(h, 0.0) for h, w in public[actor].items() if freq.get(h, 0.0) > 0}

    p = Post(list(start.order), dict(start.left), start.pot)
    history, actor, end = play(p, tokens, exact, observe)
    return p, history, actor, end, public


def sizes_of(p: Post, actor: str) -> list[float]:
    return [o["to"] for o in options(p, actor) if o["kind"] == "aggr"]


def best(results: dict) -> dict:
    """총 EV가 가장 큰 크기의 결과."""
    return results[max(results, key=lambda k: results[k]["total"])]
