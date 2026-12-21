"""ICM(Malmuth-Harville): 칩 스택을 상금 기댓값으로 바꾼다.

인원·지급 단계가 많으면(정확한 계산이 EXACT_LIMIT 경우를 넘으면) 표본으로 근사한다. Harville 순서는
'칩에 비례한 확률로 하나씩 뽑기'와 같아서, 자리마다 u ** (1 / 스택)을 뽑아 큰 순서로 등수를 매기면 된다.
늘 같은 난수열(SEED)을 쓰므로 스택이 조금씩 다른 경우(폴드·이김·짐)를 비교할 때 표본 잡음이 거의 상쇄된다.
"""

import heapq
import random
from functools import lru_cache

EXACT_LIMIT = 50_000  # 정확한 계산에서 따라갈 등수 순서의 수가 이보다 많으면 표본으로 근사한다
SAMPLES = 2000
SEED = 0


def icm(stacks: list[float], payouts: list[float]) -> list[float]:
    """자리마다의 상금 기댓값. 1등 확률은 칩 비율이고, 그다음 등수는 남은 사람들 사이에서 같은 규칙으로 정한다."""
    alive = sum(1 for s in stacks if s > 0)
    work = 1
    for k in range(min(len(payouts), alive)):
        work *= alive - k
    if work > EXACT_LIMIT:
        return list(sampled(tuple(stacks), tuple(payouts)))
    return list(exact_cached(tuple(stacks), tuple(payouts)))


@lru_cache(maxsize=4096)
def exact_cached(stacks: tuple, payouts: tuple) -> tuple:  # 같은 스택을 여러 번 묻는 일이 많다(푸시 레인지 맞추기 등)
    return tuple(exact(list(stacks), list(payouts)))


@lru_cache(maxsize=4096)
def sampled(stacks: tuple, payouts: tuple) -> tuple:
    rng = random.Random(SEED)
    alive = [i for i, s in enumerate(stacks) if s > 0]
    power = {i: 1 / stacks[i] for i in alive}
    result = [0.0] * len(stacks)
    for _ in range(SAMPLES):
        keys = [(rng.random() ** power[i], i) for i in alive]
        for place, (_, i) in enumerate(heapq.nlargest(len(payouts), keys)):
            result[i] += payouts[place]
    return tuple(r / SAMPLES for r in result)


def exact(stacks: list[float], payouts: list[float]) -> list[float]:
    result = [0.0] * len(stacks)

    def walk(left: list[int], prob: float, place: int):
        total = sum(stacks[i] for i in left)
        if place >= len(payouts) or not left or total <= 0:
            return
        for i in left:
            p = prob * stacks[i] / total
            if p:
                result[i] += p * payouts[place]
                walk([j for j in left if j != i], p, place + 1)

    walk([i for i, s in enumerate(stacks) if s > 0], 1.0, 0)
    return result


def payouts(game: dict, entries: int) -> list[float]:
    """엔트리 수에 맞는 등수별 상금(바인권 매수). 규칙 가운데 entries 이하인 마지막 것을 쓴다."""
    places = []
    for rule in game.get("payouts", []):
        if entries >= rule["entries"]:
            places = rule["places"]
    return places
