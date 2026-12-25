"""프리플랍 헤즈업 서브게임을 CFR+로 푼다.

레인지 표는 상대 레인지를 차트로 고정하고 내 최선 대응만 구한다. 여기서는 두 사람이 서로에게 맞춰 바뀌도록
반복해서(CFR+) 균형에 가까운 빈도를 구한다. 핸드는 169개 클래스이고, 카드 제거는 live_combos로 센다.
플랍을 보는 끝 노드는 에퀴티 × 실현율(range_table의 상수)로 팟을 나눈다. 두 사람 몫의 합이 팟이 되도록
실현한 에퀴티끼리의 비율로 나눈다(합이 팟이 아니면 영합 게임이 아니어서 CFR이 수렴하지 않는다).
실현율은 핸드 세기에 따라서도 달라진다: 상대 레인지에 에퀴티가 낮은 핸드는 플랍 뒤에 자주 접어 덜 실현하고, 높은 핸드는 더 실현한다.
"""
import copy
from dataclasses import dataclass, field
from operator import mul

from bots.ranges import combos
from simulations.equity import equity
from simulations.range_table import (AGGRESSOR_REALIZATION, GRID_HANDS, REALIZATION, Table, live_combos, options,
                                     playability)

# 실현율 배율 = 1 + STRENGTH_SLOPE × (상대 사전 레인지에 대한 에퀴티 − 0.5). 에퀴티 30%면 ×0.5, 70%면 ×1.5(가정).
# 100BB에서 BTN이 UTG 오픈에 콜 약 8%, BB가 BTN 오픈에 디펜스 약 80%가 되도록 골랐다(1.2면 콜이 17%·97%로 너무 넓다)
STRENGTH_SLOPE = 2.5


@dataclass
class Node:
    """결정 노드(player가 actions 가운데 고른다) 또는 끝 노드(values: 플레이어마다 [내 핸드][상대 핸드] → 가중 이익)."""
    player: int = -1
    actions: list = field(default_factory=list)  # 결정 노드: 액션 이름
    children: list = field(default_factory=list)
    values: tuple = ()  # 끝 노드: (A0, A1). A0[i][j] = 결합 가중치 × 0번 이익(0번 i, 1번 j), A1[j][i]는 1번 쪽
    regrets: list = field(default_factory=list)
    totals: list = field(default_factory=list)  # 평균 전략 누적

    def strategy(self, n: int) -> list[list[float]]:
        """후회 매칭: 양의 후회에 비례. 후회가 없으면 고르게."""
        k = len(self.actions)
        sums = [sum(r[i] for r in self.regrets) for i in range(n)]
        return [[r[i] / sums[i] if sums[i] > 0 else 1 / k for i in range(n)] for r in self.regrets]

    def average(self, n: int) -> list[list[float]]:
        k = len(self.actions)
        sums = [sum(s[i] for s in self.totals) for i in range(n)]
        return [[s[i] / sums[i] if sums[i] > 0 else 1 / k for i in range(n)] for s in self.totals]


def terminal(weights: list[list[float]], pay0: list[list[float]], pay1: list[list[float]]) -> Node:
    """weights[i][j]: 0번 핸드 i와 1번 핸드 j가 함께 나올 가중치. pay0[i][j], pay1[i][j]: 각자의 이익."""
    n, m = len(weights), len(weights[0])
    a0 = [[weights[i][j] * pay0[i][j] for j in range(m)] for i in range(n)]
    a1 = [[weights[i][j] * pay1[i][j] for i in range(n)] for j in range(m)]
    return Node(values=(a0, a1))


def decision(player: int, actions: list[str], children: list[Node], n: int) -> Node:
    return Node(player, actions, children, regrets=[[0.0] * n for _ in actions], totals=[[0.0] * n for _ in actions])


def _cfv(node: Node, p: int, rp: list[float], ro: list[float], t: int, sizes: tuple) -> list[float]:
    """p의 핸드마다 반사실 가치. rp·ro는 p와 상대의 도달 확률. t > 0이면 p의 후회와 평균 전략을 고친다(CFR+)."""
    if not node.actions:
        return [sum(map(mul, row, ro)) for row in node.values[p]]
    n = sizes[node.player]
    sigma = node.strategy(n)
    if node.player != p:
        total = [0.0] * sizes[p]
        for s, child in zip(sigma, node.children):
            total = list(map(sum, zip(total, _cfv(child, p, rp, list(map(mul, ro, s)), t, sizes))))
        return total
    values = [_cfv(child, p, list(map(mul, rp, s)), ro, t, sizes) for s, child in zip(sigma, node.children)]
    v = [sum(s[i] * vals[i] for s, vals in zip(sigma, values)) for i in range(n)]
    for r, vals, s, tot in zip(node.regrets, values, sigma, node.totals):
        for i in range(n):
            r[i] = max(0.0, r[i] + vals[i] - v[i])
            tot[i] += t * rp[i] * s[i]  # 선형 가중 평균(뒤의 반복일수록 무겁게)
    return v


def _value(node: Node, p: int, ro: list[float], sizes: tuple, best: bool) -> list[float]:
    """평균 전략끼리의 p 가치(best=False) 또는 상대 평균 전략에 대한 p의 최선 대응 가치(best=True)."""
    if not node.actions:
        return [sum(map(mul, row, ro)) for row in node.values[p]]
    sigma = node.average(sizes[node.player])
    if node.player != p:
        total = [0.0] * sizes[p]
        for s, child in zip(sigma, node.children):
            total = list(map(sum, zip(total, _value(child, p, list(map(mul, ro, s)), sizes, best))))
        return total
    values = [_value(child, p, ro, sizes, best) for child in node.children]
    if best:
        return [max(vals[i] for vals in values) for i in range(sizes[p])]
    return [sum(s[i] * vals[i] for s, vals in zip(sigma, values)) for i in range(sizes[p])]


def solve(root: Node, priors: tuple[list[float], list[float]], iterations: int) -> None:
    """CFR+(번갈아 고치기). 결과는 노드의 average()로 읽는다."""
    sizes = (len(priors[0]), len(priors[1]))
    for t in range(1, iterations + 1):
        for p in (0, 1):
            _cfv(root, p, priors[p], priors[1 - p], t, sizes)


def exploitability(root: Node, priors: tuple[list[float], list[float]], weights: list[list[float]]) -> tuple[float, float]:
    """(0번 가치, 익스플로이터빌리티): 한 판당 평균. 익스플로이터빌리티는 두 사람이 최선 대응으로 더 벌 수 있는 양의 평균이다."""
    sizes = (len(priors[0]), len(priors[1]))
    z = sum(priors[0][i] * priors[1][j] * weights[i][j] for i in range(sizes[0]) for j in range(sizes[1]))
    total = lambda p, best: sum(map(mul, priors[p], _value(root, p, priors[1 - p], sizes, best))) / z
    v0, v1 = total(0, False), total(1, False)
    return v0, ((total(0, True) - v0) + (total(1, True) - v1)) / 2


# ── 프리플랍 트리 ────────────────────────────────────────────────────────

@dataclass
class Spot:
    """푼 서브게임: 트리, 사전 레인지(0번이 처음 행동하는 자리), 자리 이름, 결합 가중치."""
    root: Node
    priors: tuple
    names: tuple
    weights: list
    pot: float  # 처음 팟(BB)


def hand_weights() -> list[list[float]]:
    """[i][j] = 핸드 i 콤보와 핸드 j 콤보가 겹치지 않고 함께 나오는 경우의 수."""
    return [[combos(h) * live_combos(v, h) for v in GRID_HANDS] for h in GRID_HANDS]


def _apply(t: Table, name: str, choice: dict) -> Table:
    """range_table.play와 같은 규칙으로 액션 하나를 적용한 새 상태."""
    t = copy.copy(t)
    t.bets, t.folded, t.acted, t.raisers, t.callers = dict(t.bets), set(t.folded), set(t.acted), list(t.raisers), list(t.callers)
    if choice["token"] == "f":
        t.folded.add(name)
    else:
        to = choice["to"]
        if to > t.to_call:
            t.last_raise = max(to - t.to_call, t.last_raise)
            t.to_call = to
            t.raisers.append(name)
            t.callers = []
            t.acted = set()
        else:
            t.callers.append(name)
        t.pot += to - t.bets[name]
        t.bets[name] = to
    t.acted.add(name)
    return t


def strength(opponent: list[float]) -> list[float]:
    """핸드마다 실현율 배율: 상대 레인지(핸드 → 비중)에 대한 에퀴티가 높을수록 크다."""
    result = []
    for h in GRID_HANDS:
        w = [p * live_combos(v, h) for v, p in zip(GRID_HANDS, opponent)]
        e = sum(x * equity(h, v) for x, v in zip(w, GRID_HANDS)) / sum(w) if sum(w) else 0.5
        result.append(1 + STRENGTH_SLOPE * (e - 0.5))
    return result


def _shares(t: Table, seats: tuple, strong: tuple) -> list[list[float]]:
    """0번 핸드 i가 1번 핸드 j를 상대로 가져갈 팟 몫. 올인이면 에퀴티, 플랍을 보면 실현한 에퀴티끼리의 비율."""
    allin = any(t.bets[s.name] >= t.total[s.name] for s in seats)
    if allin:
        return [[equity(h, v) for v in GRID_HANDS] for h in GRID_HANDS]
    raiser = t.raisers[-1] if t.raisers else None
    base = []
    for me, other in (seats, seats[::-1]):
        ip = "IP" if me.index > other.index else "OOP"
        base.append((AGGRESSOR_REALIZATION if me.name == raiser else REALIZATION)[ip])
    rows = []
    for h, k0 in zip(GRID_HANDS, strong[0]):
        r0 = base[0] * playability(h) * k0
        row = []
        for v, k1 in zip(GRID_HANDS, strong[1]):
            e, r1 = equity(h, v), base[1] * playability(v) * k1
            row.append(e * r0 / (e * r0 + (1 - e) * r1) if e * r0 + (1 - e) * r1 > 0 else 0.5)
        rows.append(row)
    return rows


def build(t: Table, seats: tuple, depth: str, allowed: tuple[set, set], weights: list[list[float]],
          priors: tuple[list[float], list[float]]) -> Node:
    """seats[0]이 지금 행동할 차례인 헤즈업 서브게임 트리. 나머지 자리는 폴드했다고 본다.
    allowed는 자리마다 고를 수 있는 액션 토큰(f, c, r, a). priors는 자리마다 처음 레인지(실현율의 핸드 세기에 쓴다).
    이익은 이 판에 낸 칩(앤티 제외)을 뺀 몫이다."""
    n = len(GRID_HANDS)
    strong = (strength(priors[1]), strength(priors[0]))

    def grow(t: Table, turn: int) -> Node:
        actor, other = seats[turn], seats[1 - turn]
        choices = [o for o in options(t, actor, depth) if o["token"] in allowed[turn]]
        children = []
        for o in choices:
            nxt = _apply(t, actor.name, o)
            if o["token"] == "f":
                won = [nxt.pot - nxt.bets[s.name] if s is other else -nxt.bets[s.name] for s in seats]
                children.append(terminal(weights, [[won[0]] * n] * n, [[won[1]] * n] * n))
            elif o["to"] <= t.to_call:  # 콜: 헤즈업에서 레이즈를 콜하면 프리플랍이 끝난다
                share = _shares(nxt, seats, strong)
                # 스택이 짧은 쪽이 올인 콜하면 큰 쪽의 남는 칩은 돌려받는다: 다투는 팟과 각자 건 몫은 작은 쪽에 맞춘다
                b0, b1 = nxt.bets[seats[0].name], nxt.bets[seats[1].name]
                eff = min(b0, b1)
                pot = nxt.pot - (b0 - eff) - (b1 - eff)
                pay0 = [[s * pot - eff for s in row] for row in share]
                pay1 = [[(1 - s) * pot - eff for s in row] for row in share]
                children.append(terminal(weights, pay0, pay1))
            else:
                children.append(grow(nxt, 1 - turn))
        return decision(turn, [o["token"] for o in choices], children, n)

    return grow(t, 0)
