"""에퀴티 실현율(EQR) 표: 핸드 클래스마다 플랍부터 봇끼리 끝까지 쳐서 프리플랍 에퀴티를 얼마나 가져가는지 잰다.

레인지 표가 레이즈·콜의 EV를 낼 때 '에퀴티 × 실현율 × 팟'으로 쓴다(손으로 정한 실현율·수딧 배율 대신).
한 판은 헤즈업 100BB에서 정해진 프리플랍 라인(오픈-콜, 3벳-콜)으로 플랍까지 간 뒤, 두 자리 모두 균형형 레귤러 봇이 친다.
실현율 = 평균(플랍부터 번 칩 ÷ 플랍 팟) ÷ 평균(체크다운했을 때 팟 몫). 같은 판의 보드로 나누어 보드 운을 지운다.
포스트플랍에서 더 벌거나 잃는 칩도 들어가서 1보다 클 수 있다(강한 패는 더 받아 낸다). 봇 전략의 품질에 따른 값이다.
다시 만들기: python -m simulations.realization [--samples 3000] (6코어로 30분쯤 걸린다)
"""

import argparse
import json
import random
import statistics
import warnings
from collections import deque
from functools import cache, partial
from multiprocessing import Pool
from pathlib import Path

from pokerkit import NoLimitTexasHoldem, StandardHighHand

from bots.ranges import RANGES, combos, parse
from bots.styles import BALANCED_REG, StyleBot
from simulations.equity import CARDS, DECK, HANDS, deal
from simulations.hand import AUTOMATIONS, chip_divmod

PATH = Path(__file__).with_name("realization.json")
BB = 1000  # 칩. 0.1BB 단위로 친다
# 헤즈업에서 1번 자리가 버튼(SB)이라 프리플랍은 먼저, 포스트플랍은 나중에(IP) 행동한다.
# 상황 → (프리플랍 라인: 숫자는 BB까지 레이즈, c는 콜·림프, 내 자리, 상대 레인지(가정: 그 라인에서 흔한 레인지))
CONTEXTS = {
    "srp.raiser.IP": ([2.5, "c"], 1, RANGES["vs_open"]["BTN"]["BB"]["call"]),
    "srp.raiser.OOP": (["c", 3, "c"], 0, RANGES["vs_open"]["BTN"]["BB"]["call"]),
    "srp.caller.IP": (["c", 3, "c"], 1, RANGES["open"]["CO"]),
    "srp.caller.OOP": ([2.5, "c"], 0, RANGES["open"]["CO"]),
    "3bp.raiser.IP": (["c", 3, 9, "c"], 1, RANGES["vs_3bet"]["IP"]["call"]),
    "3bp.raiser.OOP": ([2.5, 10, "c"], 0, RANGES["vs_3bet"]["IP"]["call"]),
    "3bp.caller.IP": ([2.5, 10, "c"], 1, RANGES["vs_open"]["CO"]["IP"]["raise"]),
    "3bp.caller.OOP": (["c", 3, 9, "c"], 0, RANGES["vs_open"]["CO"]["IP"]["raise"]),
}


def play(rng: random.Random, hero: list[str], villain: list[str], seat: int, line: list) -> tuple[float, float]:
    """한 판: (플랍부터 번 칩 ÷ 플랍 팟, 체크다운했을 때 팟 몫)."""
    rest = [c for c in DECK if c not in hero and c not in villain]
    rng.shuffle(rest)
    board, rest = rest[:5], rest[5:]
    game = NoLimitTexasHoldem(AUTOMATIONS, False, 0, (BB // 2, BB), BB, divmod=partial(chip_divmod, unit=100))
    state = game([100 * BB, 100 * BB], 2)
    state.deck_cards = deque(rest)  # 번 카드도 남은 카드에서
    for cards in ([villain, hero] if seat else [hero, villain]):
        state.deal_hole("".join(cards))
    for action in line:
        if action == "c":
            state.check_or_call()
        else:
            state.complete_bet_or_raise_to(int(action * BB))
    pot, start = state.total_pot_amount, state.stacks[seat]
    bots = [StyleBot(BALANCED_REG, rng), StyleBot(BALANCED_REG, rng)]
    streets = iter([board[:3], board[3:4], board[4:]])
    while state.status:
        if state.can_deal_board():
            state.deal_board("".join(next(streets)))
        else:
            bots[state.actor_index].act(state)
    table = [CARDS[c] for c in board]
    mine = StandardHighHand.from_game([CARDS[c] for c in hero], table)
    theirs = StandardHighHand.from_game([CARDS[c] for c in villain], table)
    return (state.stacks[seat] - start) / pot, 1.0 if mine > theirs else 0.5 if mine == theirs else 0.0


def measure(args) -> tuple[str, str, float, float]:
    """(상황, 핸드, 실현율, 표준오차)."""
    context, hand, samples, seed = args
    warnings.filterwarnings("ignore")  # 번 카드 경고: 남은 카드에서 직접 나눠 생긴다
    line, seat, spec = CONTEXTS[context]
    rng = random.Random(seed)
    random.seed(seed)  # deal()이 쓴다
    villains = sorted(parse(spec))
    weights = [combos(h) for h in villains]
    nets, shares = [], []
    while len(nets) < samples:
        hero = deal(hand, set())
        villain = deal(rng.choices(villains, weights)[0], set(hero))
        if villain is None:
            continue
        net, share = play(rng, hero, villain, seat, line)
        nets.append(net)
        shares.append(share)
    share = statistics.mean(shares)
    if share < 0.01:  # 체크다운으로 거의 못 이기는 핸드는 비율이 흔들린다
        return context, hand, 0.0, 0.0
    eqr = statistics.mean(nets) / share
    error = statistics.pstdev(n - eqr * s for n, s in zip(nets, shares)) / len(nets) ** 0.5 / share
    return context, hand, eqr, error


def build(samples: int, workers: int) -> None:
    jobs = [(c, h, samples, i * 1000 + j) for i, c in enumerate(CONTEXTS) for j, h in enumerate(HANDS)]
    table = {c: {} for c in CONTEXTS}
    with Pool(workers) as pool:
        for n, (context, hand, eqr, error) in enumerate(pool.imap_unordered(measure, jobs), 1):
            table[context][hand] = [round(eqr, 3), round(error, 3)]
            if n % 100 == 0:
                print(f"{n}/{len(jobs)}", flush=True)
    PATH.write_text(json.dumps({"samples": samples, "contexts": table}))


@cache
def _table() -> dict:
    return json.loads(PATH.read_text())["contexts"]


def realization(hand: str, pot: str, role: str, position: str) -> float:
    """hand의 실현율. pot은 'srp'(레이즈 한 번) 또는 '3bp'(3벳 이상), role은 'raiser'·'caller', position은 'IP'·'OOP'."""
    return _table()[f"{pot}.{role}.{position}"][hand][0]


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--samples", type=int, default=3000)
    parser.add_argument("--workers", type=int, default=6)
    args = parser.parse_args()
    build(args.samples, args.workers)
