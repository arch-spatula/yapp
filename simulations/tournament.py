"""스트럭처 파일대로 토너먼트를 봇끼리 진행한다.

시간은 라운드(모든 테이블이 한 판씩)로 센다. 라이브 기준 한 판에 약 2분으로 보고
레벨 시간을 라운드 수로 바꾼다. 브레이크, 늦은 등록, 데드 버튼 규칙은 다루지 않는다.
"""

import argparse
import math
import random
import tomllib
from dataclasses import dataclass
from pathlib import Path

from pokerkit import HandHistory

from bots.styles import STYLES, StyleBot
from simulations.hand import CHIP_UNIT, play_hand
from simulations.human import HumanPlayer

MINUTES_PER_HAND = 2
# 상금권(국내 펍이면 포인트·시드권) 비율. 펍마다 달라 출처가 없어 참가자 상위 20%로 가정한다.
PAID_SHARE = 0.2

# 봇 이름. 4테이블(36명)까지 겹치지 않게 넉넉히 둔다.
# 성향이나 포커 은어로 읽힐 수 있는 동물(고래, 돌고래, 상어)은 넣지 않는다.
ANIMALS = (
    "🐶강아지 🐱고양이 🐭생쥐 🐹햄스터 🐰토끼 🦊여우 🐻곰 🐼판다 🐨코알라 🐯호랑이 "
    "🦁사자 🐮소 🐷돼지 🐸개구리 🐵원숭이 🐔닭 🐧펭귄 🐦참새 🦆오리 🦅독수리 "
    "🦉부엉이 🦇박쥐 🐺늑대 🐗멧돼지 🐴말 🐝꿀벌 🐢거북 🐍뱀 🐙문어 🦀게 "
    "🐊악어 🦒기린 🐘코끼리 🦛하마 🦓얼룩말 🦘캥거루 🦔고슴도치 "
    "🦦수달 🦥나무늘보"
).split()


def load_structure(path) -> dict:
    with open(path, "rb") as fp:
        structure = tomllib.load(fp)
    amounts = [structure.get(k, 0) for k in ("start_chips", "early_chips", "buy_in")]
    amounts += [n for level in structure.get("levels", []) for n in level]
    amounts += structure.get("blinds", [])
    amounts += [structure[k]["chips"] for k in ("reentry", "addon") if k in structure]
    if any(n % CHIP_UNIT for n in amounts):
        raise ValueError(f"{path}: 칩 금액은 {CHIP_UNIT} 단위여야 합니다")
    return structure


def level_at(structure: dict, round_index: int) -> tuple[int, int, int, int]:
    """(레벨 번호, SB, BB, BB 앤티). 마지막 레벨 이후로는 레벨마다 2배로 올린다."""
    i = round_index * MINUTES_PER_HAND // structure["level_minutes"]
    levels = structure["levels"]
    sb, bb, ante = levels[min(i, len(levels) - 1)]
    factor = 2 ** max(0, i - len(levels) + 1)
    return i + 1, sb * factor, bb * factor, ante * factor


class Table:
    def __init__(self, number: int, players: list[str]):
        self.number = number
        self.seats = list(players)
        self.button = len(self.seats) - 1  # seats 안의 버튼 위치

    def order(self) -> list[str]:
        """포지션 순서(SB, BB, ..., 버튼)."""
        b = self.button % len(self.seats)
        return self.seats[b + 1:] + self.seats[:b + 1]

    def move_button(self) -> None:
        # 항상 seats 안의 위치로 둔다. len(seats)로 남기면 끝에 새로 앉은 사람이 버튼이 된다.
        self.button = (self.button + 1) % len(self.seats)

    def remove(self, player: str) -> None:
        i = self.seats.index(player)
        del self.seats[i]
        if i <= self.button:
            self.button -= 1


def balance(tables: list[Table], seats: int) -> None:
    """테이블을 합칠 수 있으면 합치고, 인원 차이가 2명 이상이면 옮긴다."""
    tables[:] = [t for t in tables if t.seats]
    while len(tables) > 1 and sum(len(t.seats) for t in tables) <= (len(tables) - 1) * seats:
        broken = min(tables, key=lambda t: len(t.seats))
        tables.remove(broken)
        for player in broken.seats:
            min(tables, key=lambda t: len(t.seats)).seats.append(player)
    while True:
        big = max(tables, key=lambda t: len(t.seats))
        small = min(tables, key=lambda t: len(t.seats))
        if len(big.seats) - len(small.seats) <= 1:
            break
        player = big.order()[1]  # 다음 판 BB가 될 사람을 옮긴다
        big.remove(player)
        small.seats.append(player)


@dataclass
class Result:
    places: dict[str, int]
    entries: dict[str, int]
    addons: dict[str, int]
    total_chips: int


def run_tournament(structure: dict, bots: dict, rng: random.Random, record: list | None = None) -> Result:
    """record에 목록을 넘기면 판이 끝날 때마다 HandHistory를 덧붙인다(중단돼도 남는다)."""
    seats = structure["seats"]
    start = structure["start_chips"] + structure.get("early_chips", 0)
    reentry = structure.get("reentry")
    addon = structure.get("addon")

    players = list(bots)
    rng.shuffle(players)
    table_count = math.ceil(len(players) / seats)
    tables = [Table(i + 1, players[i::table_count]) for i in range(table_count)]

    stacks = dict.fromkeys(players, start)
    entries = dict.fromkeys(players, 1)
    addons = dict.fromkeys(players, 0)
    total = start * len(players)
    places: dict[str, int] = {}
    alive = set(players)
    addon_done = False
    round_index = 0

    paid = max(1, math.ceil(len(players) * PAID_SHARE))
    while len(alive) > 1:
        level, sb, bb, ante = level_at(structure, round_index)
        on_bubble = paid < len(alive) <= paid + max(1, paid // 2)  # 상금권 바로 앞
        for player in alive:
            if hasattr(bots[player], "bubble"):
                bots[player].bubble(on_bubble)
        if addon and not addon_done and level >= addon["at_level"]:
            for player in alive:
                if not getattr(bots[player], "wants_addon", lambda: True)():
                    continue
                stacks[player] += addon["chips"]
                addons[player] += 1
                total += addon["chips"]
            addon_done = True

        for table in list(tables):
            if len(table.seats) < 2:
                continue
            order = table.order()
            state, hh = play_hand([bots[p] for p in order], [stacks[p] for p in order], sb, bb, ante, rng, order)
            before = {p: stacks[p] for p in order}
            stacks.update(zip(order, state.stacks))
            table.move_button()
            if record is not None:
                hh.event = structure["name"]
                hh.hand = len(record) + 1
                hh.level = level
                hh.table = table.number
                hh.players = order
                record.append(hh)

            busted = []
            for player in order:
                if stacks[player]:
                    continue
                if (
                    reentry
                    and level <= reentry["until_level"]
                    and entries[player] <= reentry["max"]
                    and getattr(bots[player], "wants_reentry", lambda: True)()
                ):
                    stacks[player] = reentry["chips"]
                    entries[player] += 1
                    total += reentry["chips"]
                else:
                    busted.append(player)
            # 같은 판에서 여럿 탈락하면 판 시작 스택이 컸던 사람이 높은 순위다.
            for player in sorted(busted, key=lambda p: before[p]):
                places[player] = len(alive)
                alive.remove(player)
                table.remove(player)

        balance(tables, seats)
        assert sum(stacks[p] for p in alive) == total, "칩 총합이 맞지 않습니다"
        round_index += 1

    (winner,) = alive
    places[winner] = 1
    return Result(places, entries, addons, total)


def make_bots(count: int, rng: random.Random) -> dict:
    """성향을 필드 빈도(Style.weight)대로 무작위로 뽑는다. 모든 성향이 매번 나오지는 않는다.

    이름은 동물 이모지와 이름('🦊여우' 등)을 무작위로 붙이고 성향은 드러내지 않는다.
    성향은 플레이어가 관찰해서 붙인다. 실제 성향은 bot.style로 알 수 있다.
    """
    styles = rng.choices(STYLES, weights=[s.weight for s in STYLES], k=count)
    names = rng.sample(ANIMALS, count)
    return {name: StyleBot(style, rng) for name, style in zip(names, styles)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="봇 토너먼트를 진행하고 PHH로 저장합니다.")
    parser.add_argument("structure", help="simulations/structures/*.toml")
    parser.add_argument("--players", type=int, help="참가 인원 (기본: 한 테이블)")
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--human", metavar="이름", help="이 이름으로 직접 참여")
    args = parser.parse_args()

    structure = load_structure(args.structure)
    rng = random.Random(args.seed)
    players = args.players or structure["seats"]
    bots = make_bots(players - 1 if args.human else players, rng)
    if args.human:
        bots[args.human] = HumanPlayer(args.human)
    hands = []
    try:
        result = run_tournament(structure, bots, rng, record=hands)
    finally:
        path = Path("records") / f"{Path(args.structure).stem}-{args.seed}.phhs"
        path.parent.mkdir(exist_ok=True)
        with path.open("wb") as fp:
            HandHistory.dump_all(hands, fp)
        print(f"\n{structure['name']} · {len(bots)}명 · {len(hands)}판 → {path}")

    for player, place in sorted(result.places.items(), key=lambda kv: kv[1]):
        extra = f" (엔트리 {result.entries[player]}, 애드온 {result.addons[player]})"
        print(f"{place:3}위 {player}{extra}")
