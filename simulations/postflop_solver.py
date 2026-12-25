"""헤즈업 플랍~리버를 MCCFR(외부 샘플링)로 풀고, 그 균형에서 핸드마다 실현율을 잰다.

realization.py는 봇끼리 쳐서 실현율을 쟀다. 봇은 손 세기를 범주로만 보고 정해진 규칙으로 치므로, 봇의 약점을 이용하는
핸드가 높게 나온다. 여기서는 두 사람이 서로에게 맞춰 치는 균형(근사)에서 잰다.

추상화(가정):
- 카드: 스트리트마다 버킷 = 메이드 단계(11) × 드로우 단계(4, 리버는 없음). A하이는 키커 강약으로, 플랍은 백도어 드로우로도
  나눈다. 정보 집합은 지금 스트리트 버킷과 베팅 기록이다(앞 스트리트 버킷은 잊는다).
- 베팅: 스트리트마다 벳 크기 하나(SIZES), 레이즈는 상대 벳의 RAISE배로 한 번까지. 스택의 JAM_SHARE를 넘으면 올인.
- 두 사람의 시작 스택은 같다(사이드 팟이 없다).
"""
import argparse
import json
import random
from dataclasses import dataclass, field
from multiprocessing import Pool
from pathlib import Path

from bots.ranges import RANGES, combos, parse
from simulations.board import DECK, cards_of
from simulations.postflop import VALUES, score
from simulations.range_table import GRID_HANDS, JAM_SHARE

PATH = Path(__file__).with_name("postflop_realization.json")
SIZES = {1: 0.5, 2: 0.66, 3: 0.75}  # 스트리트(1 플랍, 2 턴, 3 리버) → 벳 크기(팟 대비)
RAISE = 3.0  # 레이즈 = 상대 벳의 이 배수까지
MAX_AGGRESSION = 2  # 스트리트마다 벳 + 레이즈 한 번
KIND = 16 ** 5  # score()의 족보 자리


# ── 버킷 ────────────────────────────────────────────────────────────────

def made_tier(hole, board) -> int:
    """0 에어, 1 A하이, 2 약한 페어, 3 미들 페어, 4 탑페어 약한 키커, 5 탑페어 강한 키커·오버페어, 6 투페어, 7 셋·트립스,
    8 스트레이트, 9 플러시, 10 풀하우스 이상. 보드만으로 된 족보는 내 것으로 치지 않는다."""
    kind = score(list(hole) + list(board)) // KIND
    board_kind = score(board) // KIND if len({c[0] for c in board}) > 1 else 7  # 보드 네 장이 쿼드면 score가 키커를 못 찾는다
    if kind > board_kind and kind >= 4:
        return {4: 8, 5: 9}.get(kind, 10)
    h1, h2 = sorted((VALUES[c[0]] for c in hole), reverse=True)
    ranks = sorted({VALUES[c[0]] for c in board}, reverse=True)
    if kind == 3 and board_kind < 3:
        return 7
    if h1 == h2:
        if h1 > ranks[0]:
            return 5
        return 3 if len(ranks) > 1 and h1 > ranks[1] else 2
    hits = [h for h in (h1, h2) if h in ranks]
    if len(hits) == 2:
        return 6
    if hits:
        if hits[0] == ranks[0]:
            kicker = h2 if hits[0] == h1 else h1
            return 5 if kicker >= 12 else 4
        return 3 if hits[0] == ranks[1] else 2
    return 1 if h1 == 14 else 0


def draw_tier(hole, board) -> int:
    """0 없음, 1 거트샷, 2 양방향 스트레이트 드로우·넛이 아닌 플러시 드로우, 3 넛 플러시 드로우·플러시 드로우 + 스트레이트 드로우."""
    cards = list(hole) + list(board)
    flush = 0
    for suit in {c[1] for c in hole}:
        if sum(1 for c in cards if c[1] == suit) == 4:
            mine = max(VALUES[c[0]] for c in hole if c[1] == suit)
            higher = [v for v in range(mine + 1, 15) if not any(VALUES[c[0]] == v and c[1] == suit for c in board)]
            flush = max(flush, 2 if not higher else 1)
    values = {VALUES[c[0]] for c in cards}
    values |= {1} if 14 in values else set()
    mine = {VALUES[c[0]] for c in hole}
    mine |= {1} if 14 in mine else set()
    outs = 0
    for v in range(2, 15):
        if v in values:
            continue
        s = values | {v} | ({1} if v == 14 else set())
        if any(all(x in s for x in range(low, low + 5)) and mine & set(range(low, low + 5)) for low in range(1, 11)):
            outs += 1
    straight = 2 if outs >= 2 else outs
    if flush and straight:
        return 3
    if flush == 2:
        return 3
    return max(2 if flush else 0, straight)


def backdoor_tier(hole, board) -> int:
    """플랍의 백도어 드로우: 0 없음, 1 백도어 스트레이트·넛이 아닌 백도어 플러시, 2 넛 백도어 플러시·백도어 둘 다."""
    cards = list(hole) + list(board)
    flush = 0
    for suit in {c[1] for c in hole}:
        if sum(1 for c in cards if c[1] == suit) == 3:
            mine = max(VALUES[c[0]] for c in hole if c[1] == suit)
            higher = [v for v in range(mine + 1, 15) if not any(VALUES[c[0]] == v and c[1] == suit for c in board)]
            flush = max(flush, 2 if not higher else 1)
    values = {VALUES[c[0]] for c in cards}
    values |= {1} if 14 in values else set()
    mine = {VALUES[c[0]] for c in hole}
    mine |= {1} if 14 in mine else set()
    straight = any(len(values & set(range(low, low + 5))) >= 3 and mine & set(range(low, low + 5)) for low in range(1, 11))
    return 2 if flush == 2 or (flush and straight) else 1 if flush or straight else 0


def bucket(hole, board) -> tuple:
    """(메이드 단계, A하이 키커가 Q 이상인가, 드로우 단계, 백도어 단계). 쓰지 않는 자리는 0이다."""
    made = made_tier(hole, board)
    kicker = int(made == 1 and min(VALUES[c[0]] for c in hole) >= 12)
    if len(board) == 5 or made >= 6:
        return made, kicker, 0, 0
    return made, kicker, draw_tier(hole, board), backdoor_tier(hole, board) if len(board) == 3 else 0


# ── 게임 ───────────────────────────────────────────────────────────────

@dataclass
class Deal:
    holes: tuple  # (0번 OOP 핸드, 1번 IP 핸드)
    buckets: tuple  # [플레이어][스트리트 1~3] (0번 자리는 비운다)
    share: tuple  # 쇼다운 팟 몫(이김 1, 비김 0.5, 짐 0)


@dataclass
class Solver:
    """pot·stack은 플랍을 시작할 때(BB). ranges는 (OOP, IP)의 핸드 → 비중. board는 정해 둔 보드 카드(없으면 무작위)."""
    pot: float
    stack: float
    ranges: tuple
    board: tuple = ()
    sizes: dict = field(default_factory=lambda: dict(SIZES))
    aggression: int = MAX_AGGRESSION
    regrets: dict = field(default_factory=dict)
    totals: dict = field(default_factory=dict)

    def __post_init__(self):
        self.combos = []
        for rng in self.ranges:
            pairs = [(tuple(c), w) for h, w in rng.items() if w > 0 for c in cards_of(h, set(self.board))]
            self.combos.append(([c for c, _ in pairs], [w for _, w in pairs]))
        self.street0 = {0: 1, 3: 1, 4: 2, 5: 3}[len(self.board)]

    def deal(self, rng: random.Random, fixed: tuple = (None, None)) -> Deal:
        while True:
            holes = tuple(f or rng.choices(cs, ws)[0] for f, (cs, ws) in zip(fixed, self.combos))
            used = set(holes[0]) | set(holes[1]) | set(self.board)
            if len(used) == 4 + len(self.board):
                break
        board = list(self.board) + rng.sample([c for c in DECK if c not in used], 5 - len(self.board))
        buckets = tuple(tuple(bucket(h, board[:2 + s]) if s >= self.street0 else -1 for s in range(4)) for h in holes)
        s0, s1 = score(list(holes[0]) + board), score(list(holes[1]) + board)
        share = 1.0 if s0 > s1 else 0.5 if s0 == s1 else 0.0
        return Deal(holes, buckets, (share, 1 - share))

    def actions(self, street: int, left: tuple, bets: tuple, aggression: int, actor: int) -> list[tuple[str, float]]:
        """(토큰, 이번에 더 내는 칩). f 폴드, k 체크, c 콜, b 벳, r 레이즈(올인 포함)."""
        to_call = bets[1 - actor] - bets[actor]
        result = [("f", 0.0), ("c", min(to_call, left[actor]))] if to_call > 0 else [("k", 0.0)]
        if aggression < self.aggression and left[actor] > to_call and left[1 - actor] > 0:
            pot = self.pot + 2 * self.stack - left[0] - left[1]
            more = self.sizes[street] * pot if to_call == 0 else RAISE * bets[1 - actor] - bets[actor]
            if more >= JAM_SHARE * left[actor]:
                more = left[actor]
            result.append(("b" if to_call == 0 else "r", more))
        return result

    def _step(self, d: Deal, p: int, street, left, bets, history, line, aggression, actor, token, more, visit):
        """액션 하나를 적용하고 그 뒤의 p 가치를 visit으로 구한다."""
        if token == "f":
            return self._payoff(d, p, left, 1 - actor)
        left = list(left)
        bets = list(bets)
        left[actor] -= more
        bets[actor] += more
        line += token
        if token in "br":
            return visit(street, tuple(left), tuple(bets), history, line, aggression + 1, 1 - actor)
        if token == "k" and line == "k":
            return visit(street, tuple(left), tuple(bets), history, line, aggression, 1)
        if street == 3 or 0 in left:  # 리버가 끝났거나 누가 올인: 쇼다운
            return self._payoff(d, p, left, None)
        return visit(street + 1, tuple(left), (0.0, 0.0), history + line + "/", "", 0, 0)

    def _payoff(self, d: Deal, p: int, left, winner) -> float:
        """p가 플랍부터 번 칩 + 처음 팟 몫(이기면 팟 전체가 돌아온다). 팟 단위가 아닌 BB."""
        pot = self.pot + 2 * self.stack - left[0] - left[1]
        share = d.share[p] if winner is None else (1.0 if winner == p else 0.0)
        return share * pot - (self.stack - left[p])

    def _sigma(self, key, n: int) -> list[float]:
        r = self.regrets.get(key)
        if r is None:
            return [1 / n] * n
        pos = [x if x > 0 else 0.0 for x in r]
        s = sum(pos)
        return [x / s for x in pos] if s > 0 else [1 / n] * n

    def average(self, key, n: int) -> list[float]:
        t = self.totals.get(key)
        s = sum(t) if t else 0
        return [x / s for x in t] if s > 0 else [1 / n] * n

    def train(self, iterations: int, seed: int = 0) -> None:
        rng = random.Random(seed)
        start = getattr(self, "done", 0)
        for t in range(start + 1, start + iterations + 1):
            d = self.deal(rng)
            for p in (0, 1):
                self._traverse(d, p, t, rng)
        self.done = start + iterations

    def _traverse(self, d: Deal, p: int, t: int, rng: random.Random) -> float:
        def visit(street, left, bets, history, line, aggression, actor):
            acts = self.actions(street, left, bets, aggression, actor)
            key = (street, d.buckets[actor][street], history + line)
            sigma = self._sigma(key, len(acts))
            step = lambda a: self._step(d, p, street, left, bets, history, line, aggression, actor, *a, visit)
            if actor != p:
                total = self.totals.setdefault(key, [0.0] * len(acts))
                for i, s in enumerate(sigma):
                    total[i] += t * s  # 선형 가중 평균 전략
                return step(acts[rng.choices(range(len(acts)), sigma)[0]])
            values = [step(a) for a in acts]
            v = sum(s * x for s, x in zip(sigma, values))
            r = self.regrets.setdefault(key, [0.0] * len(acts))
            for i, x in enumerate(values):
                r[i] = max(0.0, r[i] + x - v)  # 음의 후회는 버린다(CFR+)
            return v
        return visit(self.street0, (self.stack, self.stack), (0.0, 0.0), "", "", 0, 0)

    def value(self, d: Deal, p: int) -> float:
        """평균 전략끼리 쳤을 때 p의 가치(액션은 확률로 모두 따라간다)."""
        def visit(street, left, bets, history, line, aggression, actor):
            acts = self.actions(street, left, bets, aggression, actor)
            sigma = self.average((street, d.buckets[actor][street], history + line), len(acts))
            return sum(s * self._step(d, p, street, left, bets, history, line, aggression, actor, *a, visit)
                       for s, a in zip(sigma, acts) if s > 0)
        return visit(self.street0, (self.stack, self.stack), (0.0, 0.0), "", "", 0, 0)

    def realization(self, p: int, hand: str, samples: int, rng: random.Random) -> tuple[float, float, float, float, float]:
        """p 자리에서 hand를 들었을 때 (실현율, 표준오차, 쇼다운 몫, 가치, 보너스 표준오차). 가치는 번 칩 ÷ 처음 팟,
        실현율은 가치 ÷ 쇼다운 몫이다(realization.py와 같은 정의). 레인지 밖의 핸드도 같은 버킷의 전략으로 친다.
        쇼다운 몫이 작은 핸드는 실현율이 작은 차이에도 크게 흔들리므로, 쓸 때는 보너스(가치 − 쇼다운 몫)를 더하는 쪽이 안정하다."""
        hand_combos = cards_of(hand, set(self.board))
        nets, shares = [], []
        for _ in range(samples):
            fixed = [None, None]
            fixed[p] = tuple(rng.choice(hand_combos))
            d = self.deal(rng, tuple(fixed))
            nets.append(self.value(d, p) / self.pot)
            shares.append(d.share[p])
        share, value = sum(shares) / samples, sum(nets) / samples
        bonus = sum((n - s - value + share) ** 2 for n, s in zip(nets, shares)) / samples
        if share < 0.01:
            return 0.0, 0.0, share, value, (bonus / samples) ** 0.5
        eqr = value / share
        spread = sum((n - eqr * s) ** 2 for n, s in zip(nets, shares)) / samples
        return eqr, spread ** 0.5 / samples ** 0.5 / share, share, value, (bonus / samples) ** 0.5


# ── 상황 ───────────────────────────────────────────────────────────────

def _range(text: str) -> dict[str, float]:
    return dict.fromkeys(parse(text), 1.0)


def bonus(table: dict, context: str, hand: str) -> float:
    """플랍을 본 뒤 쇼다운 몫보다 더 버는 몫(팟 단위): 가치 − 쇼다운 몫. 스팟의 에퀴티에 더해 쓴다."""
    _, _, share, value, _ = table[context][hand]
    return value - share


# 이름 → (플랍 팟, 남은 스택, OOP 레인지, IP 레인지, OOP 상황 이름, IP 상황 이름). realization.json과 같은 상황 이름을 쓴다.
# 100BB, 앤티 없음. 오픈 2.5BB, IP 3벳 8BB, OOP 3벳 11BB(가정).
SPOTS = {
    "srp_ip": (5.5, 97.5, _range(RANGES["vs_open"]["BTN"]["BB"]["call"]), _range(RANGES["open"]["BTN"]),
               "srp.caller.OOP", "srp.raiser.IP"),
    "srp_oop": (6.5, 97.5, _range(RANGES["open"]["CO"]), _range(RANGES["vs_open"]["CO"]["IP"]["call"]),
                "srp.raiser.OOP", "srp.caller.IP"),
    "3bp_oop": (22.5, 89.0, _range(RANGES["vs_open"]["BTN"]["BB"]["raise"]), _range(RANGES["vs_3bet"]["IP"]["call"]),
                "3bp.raiser.OOP", "3bp.caller.IP"),
    "3bp_ip": (17.5, 92.0, _range(RANGES["vs_3bet"]["OOP"]["call"]), _range(RANGES["vs_open"]["CO"]["IP"]["raise"]),
               "3bp.caller.OOP", "3bp.raiser.IP"),
}


def measure_spot(args) -> dict:
    name, iterations, samples, seed = args
    pot, stack, oop, ip, *labels = SPOTS[name]
    solver = Solver(pot, stack, (oop, ip))
    solver.train(iterations, seed)
    rng = random.Random(seed + 1)
    return {labels[p]: {h: [round(x, 3) for x in solver.realization(p, h, samples, rng)] for h in GRID_HANDS}
            for p in (0, 1)}


def build(iterations: int, samples: int, workers: int) -> None:
    jobs = [(name, iterations, samples, i) for i, name in enumerate(SPOTS)]
    table = {}
    with Pool(workers) as pool:
        for result in pool.imap_unordered(measure_spot, jobs):
            table.update(result)
            print("done", list(result), flush=True)
    PATH.write_text(json.dumps({"iterations": iterations, "samples": samples, "contexts": table}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--iterations", type=int, default=200000)
    parser.add_argument("--samples", type=int, default=400)
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args()
    build(args.iterations, args.samples, args.workers)
