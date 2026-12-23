"""스트럭처 파일대로 토너먼트를 봇끼리 진행한다.

시간은 라운드(모든 테이블이 한 판씩)로 센다. 라운드마다 가장 인원이 많은 테이블의 한 판 시간(hand_minutes:
9인 약 2분, 인원이 적을수록 짧다)만큼 대회 시계가 흐르고, 레벨은 그 시계로 오른다. 브레이크, 늦은 등록, 데드 버튼 규칙은 다루지 않는다.

레벨이 오를 때 남은 블라인드·앤티·리엔트리·애드온에 더는 필요 없는 작은 칩은 컬러업한다(브레이크가 없어 레벨이 바뀔 때 한다).
스트럭처의 color_up이 "round_up"(가벼운 게임)이면 작은 칩이 하나라도 남은 사람은 새 칩 하나로 올려 받고,
"race"(기본, 진지한 게임)면 TDA 칩 레이스를 한다(chip_race).
"""

import argparse
import math
import random
import tomllib
from dataclasses import dataclass

from pokerkit import HandHistory

from bots.styles import StyleBot, random_style, style_of
from simulations.hand import CHIP_UNIT, CHIPS, play_hand, record_path
from simulations.human import HumanPlayer



def hand_minutes(players: int) -> float:
    """한 판에 걸리는 시간(분). 인원이 적을수록 빨리 돈다(가정값: 라이브 기준 9인 시간당 약 30판, 6인 40판, 헤즈업 70판)."""
    return 0.5 + players / 6


# 상금권(국내 펍이면 포인트·시드권) 비율. 펍마다 달라 출처가 없어 참가자 상위 20%로 가정한다.
PAID_SHARE = 0.2

# 봇 이름. 4테이블(36명)까지 겹치지 않게 넉넉히 둔다.
# 성향이나 포커 은어로 읽힐 수 있는 동물(고래, 돌고래, 상어)은 넣지 않는다.
ANIMALS = (
    "🐶강아지 🐱고양이 🐭생쥐 🐹햄스터 🐰토끼 🦊여우 🐻곰 🐼판다 🐨코알라 🐯호랑이 "
    "🦁사자 🐮소 🐷돼지 🐸개구리 🐵원숭이 🐔닭 🐧펭귄 🐦참새 🦆오리 🦅독수리 "
    "🦉부엉이 🦇박쥐 🐺늑대 🐗멧돼지 🐴말 🐝꿀벌 🐢거북 🐍뱀 🐙문어 🦀게 "
    "🐊악어 🦒기린 🐘코끼리 🦛하마 🦓얼룩말 🦘캥거루 🦔고슴도치 "
    "🦦수달 🦥나무늘보 🦌사슴 🐑양 🐐염소 🦜앵무새 🦩플라밍고 🦭물범 🦈상어 🐌달팽이"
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
    if structure.get("color_up", "race") not in ("race", "round_up"):
        raise ValueError(f"{path}: color_up은 race 또는 round_up이어야 합니다")
    for spec in structure.get("opponents", []):  # 상대 구성 표기가 틀리면 게임을 시작하기 전에 알린다
        style_of(spec)
    return structure


def level_at(structure: dict, minutes: float) -> tuple[int, int, int, int]:
    """대회 시작 후 minutes분일 때 (레벨 번호, SB, BB, BB 앤티). 마지막 레벨 이후로는 레벨마다 2배로 올린다."""
    i = int(minutes // structure["level_minutes"])
    levels = structure["levels"]
    sb, bb, ante = levels[min(i, len(levels) - 1)]
    factor = 2 ** max(0, i - len(levels) + 1)
    return i + 1, sb * factor, bb * factor, ante * factor


def chip_unit_at(structure: dict, minutes: float, addon_done: bool) -> int:
    """지금 필요한 가장 작은 칩: 이번 레벨부터 남은 블라인드·앤티와 아직 줄 수 있는 리엔트리·애드온 칩을 모두 나누어떨어지게 하는 가장 큰 칩."""
    levels = structure["levels"]
    i = min(int(minutes // structure["level_minutes"]), len(levels) - 1)
    amounts = [n for level in levels[i:] for n in level if n]
    reentry, addon = structure.get("reentry"), structure.get("addon")
    if reentry and i + 1 <= reentry["until_level"]:
        amounts.append(reentry["chips"])
    if addon and not addon_done:
        amounts.append(addon["chips"])
    return max(c for c in CHIPS if all(n % c == 0 for n in amounts))


def odd_chips(amount: int, old: int, new: int) -> int:
    """new보다 작은 칩(old 이상)으로 amount를 낼 때의 칩 개수. 큰 칩부터 쓴다."""
    count = 0
    for chip in sorted((c for c in CHIPS if old <= c < new), reverse=True):
        count += amount // chip
        amount %= chip
    return count


def chip_race(stacks: dict[str, int], old: int, new: int, rng: random.Random) -> tuple[dict[str, int], list[str]]:
    """한 테이블의 TDA 칩 레이스. (새 스택, 알림 문장들)을 돌려준다.

    new로 바꿀 수 있는 만큼 먼저 바꾸고, 남은 작은 칩(odd) 하나마다 카드를 한 장씩 받는다.
    남은 칩을 모두 더해 new 몇 개가 되는지 세고(반 개 이상이면 하나 더), 가장 높은 카드(같은 숫자면 ♠>♥>♦>♣)를
    가진 사람부터 하나씩 받는다. 한 사람은 하나까지만 받고, 레이스로 칩을 모두 잃은 사람은 new 하나를 받는다(탈락시키지 않는다).
    """
    odd = {p: stack % new for p, stack in stacks.items() if stack % new}
    deck = [r + s for r in "23456789TJQKA" for s in "cdhs"]  # 뒤로 갈수록 높다
    rng.shuffle(deck)
    best = {}
    for player in odd:
        cards = [deck.pop() for _ in range(odd_chips(odd[player], old, new))]
        best[player] = max(cards, key=lambda c: ("23456789TJQKA".index(c[0]), "cdhs".index(c[1])))
    total = sum(odd.values())
    prizes = total // new + (total % new * 2 >= new)
    order = sorted(best, key=lambda p: ("23456789TJQKA".index(best[p][0]), "cdhs".index(best[p][1])), reverse=True)
    winners = set(order[:prizes])
    result = dict(stacks)
    lines = []
    for player in order:
        result[player] = stacks[player] - odd[player]
        if player in winners or not result[player]:
            result[player] += new
        note = "+" if result[player] > stacks[player] else ""
        lines.append(f"{player}: 작은 칩 {odd[player]:,} → 카드 {best[player]} → {result[player]:,} ({note}{result[player] - stacks[player]:,})")
    return result, lines


class Table:
    """빈자리까지 기억하는 고정 좌석 테이블. 버튼과 블라인드는 TDA 데드 버튼 규칙을 따른다.

    BB는 매 판 다음 사람에게 한 칸씩 간다. SB는 직전 판 BB 자리, 버튼은 직전 판 SB 자리다.
    그 자리가 비었으면 SB 없이(데드 스몰 블라인드), 빈자리에 버튼을 두고(데드 버튼) 진행한다.
    헤즈업이면 BB가 아닌 사람이 버튼이자 SB다.
    옮겨 온 플레이어가 버튼과 SB 사이(두 자리 포함)에 앉았으면 버튼이 지나갈 때까지 기다린다.
    """

    def __init__(self, number: int, players: list[str], size: int):
        self.number = number
        self.seats: list[str | None] = list(players) + [None] * (size - len(players))
        # 첫 판이 SB 0번 자리, BB 그다음 사람, 버튼 마지막 사람이 되도록 "직전 판"을 꾸며 둔다.
        self.sb_seat = len(players) - 1
        self.bb_seat = 0
        self.waiting: set[str] = set()  # 옮겨 와서 아직 한 판도 받지 않은 플레이어

    @property
    def players(self) -> list[str]:
        return [p for p in self.seats if p is not None]

    def _next_occupied(self, seat: int) -> int:
        n = len(self.seats)
        return next(s % n for s in range(seat + 1, seat + 1 + n) if self.seats[s % n] is not None)

    def next_hand(self) -> tuple[list[str], bool]:
        """다음 판의 포지션 순서(SB, BB, ..., 버튼)와 데드 스몰 블라인드 여부를 돌려주고 블라인드를 옮긴다."""
        n = len(self.seats)
        bb = self._next_occupied(self.bb_seat)
        sb, button = self.bb_seat, self.sb_seat
        # 버튼부터 SB까지(두 자리 포함)에 앉은 새 플레이어는 이번 판을 쉰다.
        zone = {(button + k) % n for k in range((sb - button) % n + 1)}
        resting = {p for p in self.waiting if self.seats.index(p) in zone}
        if len(self.players) - len(resting) < 3:
            # 헤즈업이거나, 쉬게 하면 두 명만 남는 경우는 모두 받는다(헤즈업 규칙으로 BB만 번갈아 간다).
            resting = set()
        if len(self.players) == 2:
            button = self._next_occupied(bb)
            self.sb_seat, self.bb_seat = button, bb
            self.waiting.clear()
            return [self.seats[bb], self.seats[button]], False
        dead_sb = self.seats[sb] is None or self.seats[sb] in resting
        first = bb if dead_sb else sb
        seats = (self.seats[s % n] for s in range(first, first + n))
        order = [p for p in seats if p is not None and p not in resting]
        self.waiting -= set(order)
        self.sb_seat, self.bb_seat = sb, bb
        return order, dead_sb

    def remove(self, player: str) -> None:
        self.seats[self.seats.index(player)] = None
        self.waiting.discard(player)

    def seat(self, player: str) -> None:
        """옮겨 온 플레이어를 빈자리에 앉힌다.

        TDA처럼 다음 판 버튼·SB 자리(와 그 사이)는 피하고, 가장 먼저 BB가 돌아오는 자리에 앉힌다.
        그런 자리가 없으면 그 사이에 앉히고, next_hand가 버튼이 지나갈 때까지 쉬게 한다.
        """
        n = len(self.seats)
        empty = [s % n for s in range(self.bb_seat + 1, self.bb_seat + 1 + n) if self.seats[s % n] is None]
        # 다음 판 버튼 자리는 직전 SB 자리, 다음 판 SB 자리는 직전 BB 자리다.
        span = (self.bb_seat - self.sb_seat) % n
        blocked = {(self.sb_seat + k) % n for k in range(span + 1)}
        allowed = [s for s in empty if s not in blocked] or empty
        self.seats[allowed[0]] = player
        self.waiting.add(player)

    def draw_seat(self, player: str, rng: random.Random) -> None:
        """깨진 테이블에서 온 플레이어를 추첨한 빈자리에 앉힌다(TDA: SB·버튼 자리도 나올 수 있다).

        버튼과 SB 사이(두 자리 포함)에 앉으면 next_hand가 버튼이 지나갈 때까지 쉬게 한다.
        """
        self.seats[rng.choice([s for s, p in enumerate(self.seats) if p is None])] = player
        self.waiting.add(player)


def balance(tables: list[Table], seats: int, rng: random.Random) -> None:
    """TDA처럼 테이블을 합칠 수 있으면 하나를 깨고, 인원 차이가 2명 이상이면 옮긴다. 칩 수량은 보지 않는다.

    깨진 테이블의 플레이어는 추첨으로 새 자리를 받는다(인원이 적은 테이블부터 채운다).
    인원을 맞출 때는 큰 테이블에서 다음 판 BB가 될 사람을 작은 테이블의 가장 나쁜 자리(seat)로 옮긴다.
    """
    tables[:] = [t for t in tables if t.players]
    while len(tables) > 1 and sum(len(t.players) for t in tables) <= (len(tables) - 1) * seats:
        broken = min(tables, key=lambda t: len(t.players))
        tables.remove(broken)
        for player in rng.sample(broken.players, len(broken.players)):
            min(tables, key=lambda t: len(t.players)).draw_seat(player, rng)
    while True:
        big = max(tables, key=lambda t: len(t.players))
        small = min(tables, key=lambda t: len(t.players))
        if len(big.players) - len(small.players) <= 1:
            break
        player = big.seats[big._next_occupied(big.bb_seat)]  # 다음 판 BB가 될 사람을 옮긴다
        big.remove(player)
        small.seat(player)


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
    tables = [Table(i + 1, players[i::table_count], seats) for i in range(table_count)]

    stacks = dict.fromkeys(players, start)
    entries = dict.fromkeys(players, 1)
    addons = dict.fromkeys(players, 0)
    total = start * len(players)
    places: dict[str, int] = {}
    alive = set(players)
    addon_done = False
    minutes = 0.0  # 대회 시계: 라운드마다 가장 인원이 많은 테이블의 한 판 시간만큼 흐른다(테이블들은 동시에 친다)

    paid = max(1, math.ceil(len(players) * PAID_SHARE))
    unit = CHIP_UNIT
    while len(alive) > 1:
        level, sb, bb, ante = level_at(structure, minutes)
        new = chip_unit_at(structure, minutes, addon_done)
        if new > unit:
            for table in tables:
                seated = {p: stacks[p] for p in table.players}
                if structure.get("color_up", "race") == "race":
                    after, lines = chip_race(seated, unit, new, rng)
                    title = f"칩 레이스: {new:,}보다 작은 칩을 뺀다"
                else:
                    after = {p: -(-stack // new) * new for p, stack in seated.items()}
                    lines = [f"{p}: {seated[p]:,} → {after[p]:,}" for p in seated if after[p] != seated[p]]
                    title = f"컬러업: {new:,}보다 작은 칩이 남으면 {new:,}칩 하나로 올려 준다"
                total += sum(after.values()) - sum(seated.values())
                stacks.update(after)
                for player in table.players:
                    if hasattr(bots[player], "chip_race"):
                        bots[player].chip_race([f"{title} (이제 최소 칩 {new:,})"] + lines)
            unit = new
        on_bubble = paid < len(alive) <= paid + max(1, paid // 2)  # 상금권 바로 앞
        for player in alive:
            if hasattr(bots[player], "bubble"):
                bots[player].bubble(on_bubble)
            if hasattr(bots[player], "field"):  # 사람 화면: 남은 인원·상금 순위
                bots[player].field(len(alive), len(players), paid)
        if addon and not addon_done and level >= addon["at_level"]:
            for player in alive:
                if not getattr(bots[player], "wants_addon", lambda: True)():
                    continue
                stacks[player] += addon["chips"]
                addons[player] += 1
                total += addon["chips"]
            addon_done = True

        for table in list(tables):
            if len(table.players) < 2:
                continue
            order, dead_sb = table.next_hand()
            state, hh = play_hand([bots[p] for p in order], [stacks[p] for p in order], sb, bb, ante, rng, order,
                                  dead_sb=dead_sb, unit=unit)
            before = {p: stacks[p] for p in order}
            stacks.update(zip(order, state.stacks))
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

        balance(tables, seats, rng)
        assert sum(stacks[p] for p in alive) == total, "칩 총합이 맞지 않습니다"
        minutes += hand_minutes(max(len(t.players) for t in tables))

    (winner,) = alive
    places[winner] = 1
    return Result(places, entries, addons, total)


def make_bots(count: int, rng: random.Random, opponents: list[str] | None = None) -> dict:
    """성향을 필드 빈도대로 무작위로 뽑는다(random_style). 모든 성향이 매번 나오지는 않는다.

    opponents(구조 파일의 상대 구성, 예: ["FISH+DRAW_CHASER", "NIT"])가 있으면 그 성향들을 섞어 앉힌다.
    인원이 목록보다 많으면 목록을 되풀이하고, 적으면 그중 일부만 앉는다.

    이름은 동물 이모지와 이름('🦊여우' 등)을 무작위로 붙이고 성향은 드러내지 않는다.
    성향은 플레이어가 관찰해서 붙인다. 실제 성향은 bot.style로 알 수 있다.
    """
    if opponents:
        specs = []
        while len(specs) < count:  # 한 바퀴씩 섞어 잇는다: 인원이 목록 길이 이하면 성향이 겹치지 않는다
            lap = list(opponents)
            rng.shuffle(lap)
            specs += lap
        styles = [style_of(spec) for spec in specs[:count]]
    else:
        styles = [random_style(rng) for _ in range(count)]
    names = rng.sample(ANIMALS, count)
    return {name: StyleBot(style, rng) for name, style in zip(names, styles)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="봇 토너먼트를 진행하고 PHH로 저장합니다.")
    parser.add_argument("structure", help="simulations/structures/*.toml")
    parser.add_argument("--players", type=int, help="참가 인원 (기본: 구조 파일의 players, 없으면 한 테이블)")
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--human", metavar="이름", help="이 이름으로 직접 참여")
    args = parser.parse_args()

    structure = load_structure(args.structure)
    rng = random.Random(args.seed)
    players = args.players or structure.get("players", structure["seats"])
    bots = make_bots(players - 1 if args.human else players, rng, structure.get("opponents"))
    if args.human:
        bots[args.human] = HumanPlayer(args.human)
    hands = []
    try:
        result = run_tournament(structure, bots, rng, record=hands)
    finally:
        path = record_path(args.structure, args.seed)
        path.parent.mkdir(exist_ok=True)
        with path.open("wb") as fp:
            HandHistory.dump_all(hands, fp)
        print(f"\n{structure['name']} · {len(bots)}명 · {len(hands)}판 → {path}")

    for player, place in sorted(result.places.items(), key=lambda kv: kv[1]):
        extra = f" (엔트리 {result.entries[player]}, 애드온 {result.addons[player]})"
        print(f"{place:3}위 {player}{extra}")
