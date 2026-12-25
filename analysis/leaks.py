"""PHH 기록에서 플레이어별 지표를 뽑아 누수 후보를 찾는다.

액션을 하나씩 PokerKit에 적용하면서, 적용 직전 상태(스트리트, 콜 금액, 레이즈 수)로 판단한다.
"""

import argparse
from collections import Counter, defaultdict
from pathlib import Path

from pokerkit import ChipsPushing, HandHistory
from pokerkit.notation import parse_action

from simulations.board import category
from simulations.hand import chip_divmod
from simulations.human import dead_small_blind, position

# 라이브 9인 기준으로 흔히 쓰는 대략적인 범위(%). 출처가 있는 기준이 아니라 통념이므로 참고만 한다.
REFERENCE = {
    "VPIP": (15, 25),
    "PFR": (10, 20),
    "3벳": (4, 9),
    "3벳에 폴드": (40, 60),
    "C벳": (50, 75),
    "C벳에 폴드": (35, 55),
    "WTSD": (22, 32),
    "W$SD": (48, 58),
}
STATS = list(REFERENCE)
MIN_SAMPLE = 30


class PlayerStats:
    def __init__(self):
        self.counts = defaultdict(lambda: [0, 0])  # 지표 → [기회, 해당]
        self.aggressive = 0  # 포스트플랍 베팅·레이즈
        self.calls = 0  # 포스트플랍 콜
        self.hands = 0
        self.net_bb = 0.0
        self.bet_sizes = {1: [], 2: [], 3: []}  # 스트리트 → 첫 베팅 크기(베팅 직전 팟 대비 %)

    def count(self, stat: str, hit: bool) -> None:
        self.counts[stat][0] += 1
        self.counts[stat][1] += hit

    def pct(self, stat: str) -> float | None:
        opportunities, hits = self.counts[stat]
        return 100 * hits / opportunities if opportunities else None

    @property
    def af(self) -> float | None:
        if not self.calls:
            return float("inf") if self.aggressive else None  # 베팅은 했지만 콜이 한 번도 없다
        return self.aggressive / self.calls


def analyze_hand(hh: HandHistory, stats: dict) -> None:
    names = hh.players
    n = len(names)
    bb = max(hh.blinds_or_straddles)
    dead_sb = dead_small_blind(hh.blinds_or_straddles)
    state = hh.create_state()

    raises = 0  # 프리플랍 레이즈 수
    opener = aggressor = None  # 첫 레이즈한 사람, 마지막 레이즈한 사람(프리플랍)
    vpip, pfr, folded, saw_flop = set(), set(), set(), set()
    flop_bet = turn_bet = cbet = False
    cbet_responded = set()

    for action in hh.actions:
        street = state.street_index
        actor, kind = action.split()[:2]
        if actor != "d" and kind in ("f", "cc", "cbr"):
            i = int(actor[1:]) - 1
            to_call = state.checking_or_calling_amount
            if street == 0:
                if raises == 1 and i != opener:
                    stats[names[i]].count("3벳", kind == "cbr")
                if raises == 2 and i == opener:
                    stats[names[i]].count("3벳에 폴드", kind == "f")
                if kind == "cbr":
                    raises += 1
                    opener = i if raises == 1 else opener
                    aggressor = i
                    pfr.add(i)
                if kind == "cbr" or (kind == "cc" and to_call):
                    vpip.add(i)
            else:
                if street == 1:
                    if i == aggressor and not flop_bet:
                        stats[names[i]].count("C벳", kind == "cbr")
                        cbet = kind == "cbr"
                    elif cbet and i not in cbet_responded and i != aggressor:
                        stats[names[i]].count("C벳에 폴드", kind == "f")
                        cbet_responded.add(i)
                    if kind == "cbr":
                        if flop_bet:
                            cbet = False  # 레이즈가 나오면 그 뒤로는 C벳에 대한 응답이 아니다
                        flop_bet = True
                if street == 2 and i == aggressor and not flop_bet and not turn_bet:
                    stats[names[i]].count("딜레이드 C벳", kind == "cbr")
                if kind == "cbr" and not to_call:  # 레이즈가 아닌 첫 베팅만 크기를 잰다
                    size = 100 * int(action.split()[2]) / state.total_pot_amount
                    stats[names[i]].bet_sizes[street].append(size)
                if kind == "cbr" and street == 2:
                    turn_bet = True
                if kind == "cbr":
                    stats[names[i]].aggressive += 1
                elif kind == "cc" and to_call:
                    stats[names[i]].calls += 1
            if kind == "f":
                folded.add(i)

        if state.can_burn_card():  # PokerKit의 state_actions()처럼 번 카드는 '??'로 처리한다
            state.burn_card("??")
        parse_action(state, action, hh.parse_value)
        if state.street_index == 1 and not saw_flop:
            saw_flop = {i for i in range(n) if i not in folded}

    while state.status:  # 남은 자동 처리(팟 분배 등)
        if state.can_push_chips():
            state.push_chips()
        elif state.can_pull_chips():
            state.pull_chips()
        else:
            break

    showdown = saw_flop - folded if len(set(range(n)) - folded) > 1 else set()
    # 팟(메인·사이드)을 하나라도 받으면 쇼다운에서 이긴 것으로 센다. 나눠 가진 팟도 포함한다.
    won = {i for op in state.operations if isinstance(op, ChipsPushing) for i, amount in enumerate(op.amounts) if amount}
    for i, name in enumerate(names):
        s = stats[name]
        s.hands += 1
        s.net_bb += state.payoffs[i] / bb
        s.count("VPIP", i in vpip)
        s.count("PFR", i in pfr)
        s.count(f"VPIP@{position(i, n, dead_sb)}", i in vpip)
        s.count(f"PFR@{position(i, n, dead_sb)}", i in pfr)
        if i in saw_flop:
            s.count("WTSD", i in showdown)
        if i in showdown:
            s.count("W$SD", i in won)


def load(paths) -> list[HandHistory]:
    hands = []
    for path in paths:
        with open(path, "rb") as fp:
            hands += HandHistory.load_all(fp, divmod=chip_divmod)
    return hands


def analyze(hands) -> dict[str, PlayerStats]:
    stats = defaultdict(PlayerStats)
    for hh in hands:
        analyze_hand(hh, stats)
    return stats


# 스팟 문제(/quiz)가 더 자주 낼 내 누수: 키 → 이름. drill_weights가 기록에서 실수를 세고, 퀴즈는 그 비율로 스팟을 고른다
DRILLS = {"sb_open": "SB에서 오픈을 받음", "vs_3bet": "오픈했다가 3벳을 받음",
          "facing_bet": "포스트플랍 벳을 받음", "lead": "공격자에게 턴·리버 첫 행동",
          "river_bluff": "콜한 상대에게 리버 벳"}
VS_3BET_FOLD = 0.5  # 오프너가 3벳에 접어도 되는 비율(bots/ranges.py VS_3BET_CONTINUE의 OOP 계속 비율과 맞춘다)


def drill_counts(hh: HandHistory, player: str, c: Counter) -> None:
    """한 판에서 player의 누수 스팟 결정을 센다(drill_weights가 실수 수로 바꾼다)."""
    if player not in hh.players:
        return
    me = hh.players.index(player)
    dead_sb = dead_small_blind(hh.blinds_or_straddles)
    pos = position(me, len(hh.players), dead_sb)
    hole = next(a.split()[3] for a in hh.actions if a.startswith(f"d dh p{me + 1} "))
    hole = [hole[:2], hole[2:]]
    state = hh.create_state()
    raises, opener, callers, aggressor, acted = 0, None, 0, None, set()
    called_me = bluffing = False  # 포스트플랍에서 내 벳·레이즈를 누가 콜했다, 리버에 노메이드로 벳하고 응답을 기다린다
    for action in hh.actions:
        street = state.street_index
        actor, kind = action.split()[:2]
        if actor == "d" and kind == "db":
            acted = set()
        if actor != "d" and kind in ("f", "cc", "cbr"):
            i = int(actor[1:]) - 1
            to_call = state.checking_or_calling_amount
            if i == me and street == 0:
                if raises == 1 and not callers and pos == "SB":
                    c["sb_open"] += 1
                    c["sb_flat"] += kind == "cc"  # 콜러 없는 SB는 3벳 아니면 폴드
                if raises == 2 and i == opener:
                    c["vs_3bet"] += 1
                    c["vs_3bet_fold"] += kind == "f"
            elif i == me:
                board = [repr(x) for x in state.get_board_cards(0)]
                if street == 3 and not to_call and called_me and kind == "cbr" and category(hole, board) == "air":
                    bet = int(action.split()[2])
                    c["river_bluff"] += 1
                    c["river_bluff_allow"] += state.total_pot_amount / (state.total_pot_amount + bet)  # 본전인 블러프가 콜받는 비율
                    bluffing = True
                if to_call:
                    c[f"facing_fold{street}"] += kind == "f"
                    c[f"facing_allow{street}"] += to_call / state.total_pot_amount  # 1 - MDF: 벳 ÷ (벳 뒤 팟)
                elif street >= 2 and not acted and aggressor not in (None, me):
                    c["lead_spot"] += 1
                    c["lead"] += kind == "cbr" and category(hole, board) in ("pair", "air")  # 약한 패로 공격자 앞에서 먼저 벳
            if i != me and street and kind == "cc" and to_call and aggressor == me:
                called_me = True
                c["river_bluff_called"] += bluffing
                bluffing = False
            elif i != me and bluffing:  # 폴드(블러프 성공) 또는 레이즈(실패)
                c["river_bluff_called"] += kind == "cbr"
                bluffing = False
            if street == 0 and kind == "cc" and to_call and raises:
                callers += 1
            if kind == "cbr":
                raises += street == 0
                opener = i if opener is None and street == 0 else opener
                aggressor = i
            acted.add(i)
        if state.can_burn_card():
            state.burn_card("??")
        parse_action(state, action, hh.parse_value)


def drill_weights(hands, player: str = "나") -> dict[str, float]:
    """DRILLS 키 → 기록에서 센 실수 수. SB 플랫 수, 3벳에 허용보다 더 접은 수, 포스트플랍 벳에 MDF와 어긋난 폴드 수
    (스트리트마다 더 접었든 덜 접었든), 약한 패로 공격자 앞에서 먼저 벳한 수, 내 벳을 콜한 상대에게 노메이드로 리버 벳해
    본전보다 더 콜받은 수. 실수가 없으면 0."""
    c = Counter()
    for hh in hands:
        drill_counts(hh, player, c)
    return weights_of(c)


def overfolds(c: Counter) -> bool:
    """drill_counts로 센 포스트플랍 벳 대응이 MDF보다 더 접는 쪽인가(아니면 덜 접는다)."""
    return sum(c[f"facing_fold{s}"] - c[f"facing_allow{s}"] for s in (1, 2, 3)) > 0


def weights_of(c: Counter) -> dict[str, float]:
    return {"sb_open": c["sb_flat"], "vs_3bet": max(0.0, c["vs_3bet_fold"] - VS_3BET_FOLD * c["vs_3bet"]),
            "facing_bet": sum(abs(c[f"facing_fold{s}"] - c[f"facing_allow{s}"]) for s in (1, 2, 3)), "lead": c["lead"],
            "river_bluff": max(0.0, c["river_bluff_called"] - c["river_bluff_allow"])}


def fmt(value: float | None, digits=0) -> str:
    if value is None:
        return "-"
    return "∞" if value == float("inf") else f"{value:.{digits}f}"


def report(stats: dict[str, PlayerStats], player: str) -> str:
    lines = [f"전체 플레이어 요약 (판 수, VPIP/PFR/3벳/AF/WTSD, bb/100)"]
    for name, s in sorted(stats.items(), key=lambda kv: -kv[1].hands):
        values = "/".join(fmt(s.pct(k)) for k in ("VPIP", "PFR", "3벳")) + f"/{fmt(s.af, 1)}/{fmt(s.pct('WTSD'))}"
        lines.append(f"  {name:12} {s.hands:6}판  {values:22} {100 * s.net_bb / s.hands:+8.1f}")

    s = stats.get(player)
    if s is None:
        return "\n".join(lines + [f"\n'{player}'의 기록이 없습니다."])

    lines += ["", f"{player} · {s.hands}판 · {100 * s.net_bb / s.hands:+.1f} bb/100", ""]
    lines.append(f"  {'지표':10} {'값':>6} {'표본':>6}  {'참고 범위':10} 판정")
    for stat in STATS:
        value, (opportunities, _) = s.pct(stat), s.counts[stat]
        low, high = REFERENCE[stat]
        if opportunities < MIN_SAMPLE:
            verdict = "표본 부족"
        elif value < low:
            verdict = "낮음 ←"
        elif value > high:
            verdict = "높음 ←"
        else:
            verdict = ""
        lines.append(f"  {stat:10} {fmt(value):>5}% {opportunities:6}  {low:>3}~{high:<3}%    {verdict}")
    lines.append(f"  {'AF':10} {fmt(s.af, 1):>6} {s.calls:6}  {'2~4':10} (포스트플랍 베팅·레이즈 ÷ 콜)")
    opportunities = s.counts["딜레이드 C벳"][0]
    lines.append(f"  {'딜레이드 C벳':10} {fmt(s.pct('딜레이드 C벳')):>5}% {opportunities:6}  {'-':10} (플랍 체크 후 턴 베팅)")
    sizes = []
    for street, label in ((1, "플랍"), (2, "턴"), (3, "리버")):
        bets = s.bet_sizes[street]
        sizes.append(f"{label} {fmt(sum(bets) / len(bets) if bets else None)}% ({len(bets)})")
    lines.append(f"  베팅 크기 (팟 대비 평균, 표본): " + " · ".join(sizes))

    lines += ["", "  포지션별 VPIP / PFR (표본)"]
    order = ["UTG", "UTG+1", "UTG+2", "UTG+3", "UTG+4", "LJ", "HJ", "CO", "BTN", "SB", "BB", "BTN/SB"]
    for pos in order:
        if s.counts[f"VPIP@{pos}"][0]:
            lines.append(
                f"  {pos:7} {fmt(s.pct(f'VPIP@{pos}')):>4}% / {fmt(s.pct(f'PFR@{pos}')):>3}%  ({s.counts[f'VPIP@{pos}'][0]})"
            )
    lines.append(f"\n  참고 범위는 라이브 9인 기준 통념이며, 표본 {MIN_SAMPLE}번 미만인 지표는 판정하지 않습니다.")
    return "\n".join(lines)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="PHH 기록에서 지표를 뽑아 누수 후보를 보여 줍니다.")
    parser.add_argument("files", nargs="*", help="기본: records/*.phhs")
    parser.add_argument("--player", default="나")
    args = parser.parse_args()

    paths = args.files or sorted(Path("records").glob("*.phhs"))
    print(report(analyze(load(paths)), args.player))
