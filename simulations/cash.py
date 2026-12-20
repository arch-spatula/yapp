"""스트럭처 파일대로 캐시 게임을 봇끼리 진행한다."""

import argparse
import random
from pathlib import Path

from pokerkit import HandHistory

from simulations.hand import play_hand
from simulations.human import HumanPlayer
from simulations.tournament import load_structure, make_bots


def run_cash(structure: dict, bots: dict, hands: int, rng: random.Random, record: list | None = None):
    """판 수만큼 진행하고 선수별 손익을 돌려준다.

    스택이 BB보다 적어지면 바이인만큼 다시 산다. buy_in_amount(바이인)이 있는 플레이어는 그 금액만큼 산다. 버튼은 매 판 한 칸씩 돈다.
    record에 목록을 넘기면 판이 끝날 때마다 HandHistory를 덧붙인다(중단돼도 남는다).
    """
    sb, bb = structure["blinds"]
    buy_in = structure["buy_in"]
    seats = list(bots)

    def stake(player):
        hook = getattr(bots[player], "buy_in_amount", None)
        return hook(buy_in) if hook else buy_in

    stacks = {p: stake(p) for p in seats}
    invested = dict(stacks)

    for n in range(hands):
        for player in seats:
            if stacks[player] < bb:
                amount = stake(player)
                stacks[player] += amount
                invested[player] += amount
        b = n % len(seats)
        order = seats[b + 1:] + seats[:b + 1]
        state, hh = play_hand([bots[p] for p in order], [stacks[p] for p in order], sb, bb, 0, rng, order)
        stacks.update(zip(order, state.stacks))
        if record is not None:
            hh.event = structure["name"]
            hh.hand = n + 1
            hh.players = order
            record.append(hh)

    return {p: stacks[p] - invested[p] for p in seats}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="봇 캐시 게임을 진행하고 PHH로 저장합니다.")
    parser.add_argument("structure", help="simulations/structures/cash-*.toml")
    parser.add_argument("--hands", type=int, default=1000)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--human", metavar="이름", help="이 이름으로 직접 참여")
    args = parser.parse_args()

    structure = load_structure(args.structure)
    rng = random.Random(args.seed)
    bots = make_bots(structure["seats"] - 1 if args.human else structure["seats"], rng)
    if args.human:
        bots[args.human] = HumanPlayer(args.human)
    histories = []
    try:
        net = run_cash(structure, bots, args.hands, rng, record=histories)
    finally:
        path = Path("records") / f"{Path(args.structure).stem}-{args.seed}.phhs"
        path.parent.mkdir(exist_ok=True)
        with path.open("wb") as fp:
            HandHistory.dump_all(histories, fp)
        print(f"\n{len(histories)}판 저장 → {path}")

    bb = structure["blinds"][1]
    print(structure["name"])
    for player, chips in sorted(net.items(), key=lambda kv: -kv[1]):
        print(f"{player:12} {chips:+9} ({chips / bb / args.hands * 100:+.1f} bb/100)")
