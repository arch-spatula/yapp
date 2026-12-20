"""ICM(Malmuth-Harville): 칩 스택을 상금 기댓값으로 바꾼다."""


def icm(stacks: list[float], payouts: list[float]) -> list[float]:
    """자리마다의 상금 기댓값. 1등 확률은 칩 비율이고, 그다음 등수는 남은 사람들 사이에서 같은 규칙으로 정한다."""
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
