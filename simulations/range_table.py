"""레인지 표 페이지(/ranges)의 데이터: 프리플랍 액션 트리에서 지금 행동할 자리의 균형 레인지와 상대 읽음에 따른 조정.

트리는 UTG(헤즈업은 버튼)부터 자리마다 폴드·콜·레이즈·올인을 고르며 내려간다. 5벳·6벳·콜드콜·올인 모두 된다.
차트는 지금 행동할 자리의 전략이다. 그 자리는 성향 없이 기준(균형) 레인지에서 출발하고, 다른 자리의 읽음
(언노운·레크·레귤러·기준 또는 특정 성향·습관)에 맞춰 콜 폭과 블러프 빈도를 조정한다. 읽음이 없으면 기준(균형)이다
(솔버처럼 기본은 균형이고, 읽음을 정하는 것이 노드 락에 해당한다).

레이즈 레인지는 밸류와 블러프로 나눈다. 밸류와 콜은 ranges.toml의 기준 표(가정값)를 쓰고, 블러프는 손으로 고르지 않는다.
밸류·콜이 아닌 모든 핸드에 대해 레이즈의 EV를 계산해 0보다 큰 핸드만 블러프 후보로 둔다:
  EV = 모두 폴드할 확률 × 팟 + 콜받을 확률 × (에퀴티 × 실현율 × 콜받은 팟 − 내가 더 넣는 칩) − 다시 올려질 확률 × 내가 더 넣는 칩
폴드·콜·다시 올릴 확률은 받는 사람들이 이 줄에서 실제로 한 액션의 레인지와, 내 레이즈를 받았을 때 계속하는 레인지로
구한다(둘 다 읽음으로 넓히거나 좁히고, 내 카드가 막는 콤보를 뺀다). 에퀴티는 simulations/equity.json(몬테카를로) 표다.
상대 레인지를 고정하면 블러프가 끝없이 늘어나므로 균형으로 묶는다: 블러프 비율(블러프 ÷ 레이즈 콤보)은 받는 사람의
팟 오즈(콜할 금액 ÷ 콜한 뒤 팟)까지만 두고, 그 안에서 EV가 높은 후보부터 채운다(마지막 핸드는 빈도를 섞는다).
오픈도 같은 방식이되(맞서는 사람은 계속 레인지가 가장 넓은 자리) 레인지를 넓히지 않고 기준 표의 가장 약한 쪽을 그만큼 블러프로 바꾼다.
실현율에는 플레이어빌리티(수딧·커넥터는 높게, 오프수트·갭은 낮게) 배율을 곱한다.
레인지 유형(리니어·머지드·폴러라이즈드·컨덴스드)은 range_shape가 핸드 강도 순서로 정한다. 밸류의 가장 약한 쪽은 레이즈와 콜, 콜의 가장 약한 쪽은
콜과 폴드를 섞는다. 실현율·레이즈 크기·기준 표는 가정이고, 상대 레인지를 고정한 한 단계 계산이라 균형(내시) 해는 아니다.
"""

import math
import tomllib
from dataclasses import dataclass, replace
from functools import cache, lru_cache
from pathlib import Path
from urllib.parse import parse_qs

from bots.ranges import GRID, ORDER, RANGES, RANKS, chen, combos, parse, scale, vs_3bet_key
from bots.styles import (BALANCED_REG, BASE_STYLES, DEPTHS, FISH, GLASS_CANNON, LAG, MANIAC, NIT, LIMP_JAM, OPENER_GROUP, PUSH, RESHOVE_BB, SB_LIMP_JAM,
                         SEATS_FROM_BUTTON, SQUEEZE_PER_CALLER, STATION, TAG, TIGHT_PASSIVE, TRAITS, WHALE, Style,
                         combine, depth_label, stack_depth, style_range, vs_open_key)
from simulations.board import CATEGORIES, advantage, analyze, combo_class, is_combo, parse_board, texture
from simulations.equity import equity
from simulations.human import position
from simulations.icm import icm, payouts as game_payouts
from simulations.postflop import NO_LEAN, STREETS, Post, frozen, lean, node as post_node, options as post_options, replay, sizes_of

TABLE_SIZES = list(range(2, 12))
START_STACKS = [10, 15, 20, 25, 30, 40, 50, 60, 80, 100, 150, 200]  # 경기 시작 스택(BB): 솔버 MTT 차트에서 흔히 나누는 깊이
MAX_BB = 10000  # 입력받는 스택·얼리칩(BB)의 상한
# 앤티: 이름 → (화면 이름, 자리 하나가 내는 앤티를 (인원, 자리가 BB인지)로 구하는 함수)
ANTES = {"none": ("없음", lambda n, bb: 0.0), "bb": ("BB 앤티 (1BB)", lambda n, bb: 1.0 if bb else 0.0),
         "all": ("전원 앤티 (각 0.125BB · 주로 온라인)", lambda n, bb: 0.125)}
# 바이인 정책: 이름 → (화면 이름, 고를 수 있는 횟수). 리엔트리는 총 참여 횟수를 숫자로 받고(기본 2),
# 리바이는 첫 바이인 이후 횟수를 고른다. 0회는 무제한이다. 레인지에는 반영하지 않고 표시만 한다.
BUY_INS = {"freezeout": ("프리즈아웃", []), "reentry": ("리엔트리", []), "rebuy": ("리바이", [1, 2, 3, 0])}
# 레이즈 크기 정하는 방법(사람마다 다르다): 이름 → 화면 이름
#   auto   오픈은 OPEN_BB(매장 게임이 open_bb를 정하면 그 값, +림퍼당 1BB), 3벳은 IP 3배·OOP 4배(+콜러당 1배), 4벳부터 IP 2.2배·OOP 2.5배
#   live   라이브 게임에서 자주 보이는 방법: 얼리 포지션 4.5배, 레이트 포지션(CO·BTN) 3.5배. 오픈과 3벳에 쓰고
#          (림퍼·콜러당 1배 더), 4벳부터는 auto와 같다. 블라인드는 포지션이 없어 얼리로 친다(가정).
#   mss    Mastering Small Stakes No-Limit Hold'em의 오픈: 지금 팟 + 3BB, 얼리(UTG~UTG+4)는 +1BB, 미들(LJ·HJ)은 +0.5BB.
#          3벳부터는 auto와 같다.
#   custom 오픈(BB)·3벳 배수·4벳 이후 배수를 직접 넣는다.
# 브랜드(매장)별 토너먼트 구조(참고값): brands/<브랜드>.toml 하나가 브랜드 하나다.
BRANDS = {p.stem: tomllib.loads(p.read_text()) for p in sorted(Path(__file__).with_name("brands").glob("*.toml"))}
PLANNED_BRANDS = ["미믹", "야자수", "러너펍", "잭펍", "치즈펍"]  # 구조를 아직 넣지 않은 브랜드(목록에 '예정'으로만 보인다)
SIZINGS = {"auto": "자동", "live": "라이브 4.5x/3.5x", "mss": "MSS 팟+3BB", "custom": "커스텀"}
OPEN_BB = 2.0  # 자동 방법의 오픈 크기(BB). 봇이 게임에서 쓰는 open_bb(ranges.toml)와는 따로 둔다
CUSTOM_DEFAULTS = {"open": OPEN_BB, "three": 3.5, "four": 2.3}
ANTE_EXPONENT = 0.4  # 앤티로 커진 팟 비율에 이 지수를 씌운 만큼 오픈·디펜스를 넓힌다(가정)
BASELINE = replace(TAG, name="BASELINE", label="기준")  # TAG는 모든 배율이 1이라 기준 레인지 그대로다
# 상대 분류: 이름 → (화면 이름, 소속 성향). 레인지는 소속 성향을 필드 빈도(weight)로 가중 평균한다(분류는 가정).
GROUPS = {"UNKNOWN": ("언노운", BASE_STYLES),
          "REC": ("레크", (FISH, WHALE, STATION, TIGHT_PASSIVE, MANIAC)),
          "REG": ("레귤러", (TAG, LAG, NIT, GLASS_CANNON, BALANCED_REG))}
FACTOR_LIMITS = (0.4, 2.0)  # 상대에 맞춘 조정 배율의 범위
# 상대 레인지가 2배 넓다고 내 대응까지 2배로 넓히지는 않는다. 조정은 상대 배율의 제곱근만큼 한다(가정).
# 섞는 빈도(가정): 블러프 레이즈, 밸류의 가장 약한 쪽 레이즈, 콜의 가장 약한 쪽 콜, 오픈의 가장 약한 쪽 오픈
VALUE_EDGE_FREQ, CALL_EDGE_FREQ, OPEN_EDGE_FREQ = 0.6, 0.5, 0.5
REALIZATION = {"IP": 0.9, "OOP": 0.75}  # 콜받고 플랍을 보면 에퀴티를 이만큼만 실현한다고 본다(가정). 올인은 1.
AGGRESSOR_REALIZATION = {"IP": 1.0, "OOP": 0.85}  # 내 레이즈가 콜을 받으면 이니셔티브(c벳 폴드 에퀴티)로 더 실현한다(가정)
# 플레이어빌리티: 수딧·커넥터는 플랍 뒤 에퀴티를 더 잘 실현하고 오프수트·갭이 큰 핸드는 덜 실현한다(가정, 실현율에 곱한다).
SUITED, OFFSUIT = 1.1, 0.85
GAP_PLAY = {0: 1.05, 1: 1.05, 2: 1.0}  # 두 카드 사이 빈 랭크 수 → 배율(그보다 크면 GAP_WIDE)
GAP_WIDE = 0.95
PRE_MIX = 0.006  # 프리플랍 블러프·오픈 빈도 섞기의 폭(τ = 팟 × 이 값, BB). 클수록 경계 근처를 넓게 섞는다(가정)
MIN_FREQ = 0.05  # 이보다 낮은 빈도는 0으로 본다
JAM_SPR = 3  # 포스트플랍에서 남은 스택이 팟의 이만큼보다 크면 올인을 추천하지 않는다
OVERBET = 100  # 팟의 이 %보다 큰 벳(올인 포함)은 넛 어드밴티지가 있고, 오버벳은 벳 레인지가 폴러라이즈드(넛 + 블러프)일 때만 추천한다
JAM_SHARE = 0.4  # 레이즈 크기가 스택의 이만큼 이상이면 올인으로 바꾼다
OVERCALL_PER_CALLER = 0.8  # 콜러가 한 명 늘 때마다 오버콜 폭을 이 배로 좁힌다(가정)
# 셔브 구간: 푸시폴드보다 깊고 유효스택이 이 BB 이하면 오픈을 핸드마다 미니 레이즈와 오픈 셔브로 나눈다.
# 리쉬브를 받으면 콜할 핸드는 미니 레이즈(레이즈·콜), 나머지는 미니 레이즈·폴드와 오픈 셔브의 EV를 비교한다
SHOVE_BB = 20
THREE_BET_JAM_BB = 40  # 유효스택이 이 BB 이하면 오픈을 받았을 때 3벳을 작은 3벳과 3벳 올인으로 나눈다


@dataclass(frozen=True)
class Read:
    """한 자리에 대한 읽음. members의 (성향, 비중)으로 레인지 폭을 가중 평균한다."""
    name: str  # 쿼리 값: UNKNOWN, REC, REG, BASELINE, 'NIT:ACE_MAGNET,TILTER'
    label: str
    members: tuple[tuple[Style, float], ...]


def parse_read(text: str) -> Read | None:
    """'REC', 'BASELINE', 'NIT:ACE_MAGNET,TILTER' → Read. 모르는 값이면 None."""
    kind, _, traits = text.partition(":")
    if kind in GROUPS:
        label, styles = GROUPS[kind]
        return Read(kind, label, tuple((s, s.weight) for s in styles))
    if kind == "BASELINE":
        return Read(kind, "기준(균형)", ((BASELINE, 1),))
    base = next((s for s in BASE_STYLES if s.name == kind), None)
    if base is None:
        return None
    style = combine(base, *[t for t in TRAITS if t.name in traits.split(",")])
    return Read(text, style.label, ((style, 1),))


DEFAULT_READ = parse_read("BASELINE")  # 읽음을 정하지 않은 자리


@dataclass
class Seat:
    name: str  # 화면 자리 이름(UTG, BTN …)
    key: str  # 레인지 자리 이름(SEATS_FROM_BUTTON 키, SB, BB, BTN/SB)
    index: int  # 포지션 순서(SB=0, BB=1, …, 버튼). 라이브 테이블 좌석 번호는 index + 1이다.
    stack: float  # 이 판 시작 스택(BB, 블라인드·앤티 내기 전)
    read: Read  # 이 자리에 대한 읽음. 정하지 않았으면 기준(균형)


def preflop_order(count: int) -> list[int]:
    """프리플랍 행동 순서(포지션 순서 번호): UTG … 버튼, SB, BB. 헤즈업은 버튼·SB, BB."""
    return [1, 0] if count == 2 else list(range(2, count)) + [0, 1]


def range_key(index: int, count: int) -> str:
    name = position(index, count)
    return name if name in ("SB", "BB", "BTN/SB") else SEATS_FROM_BUTTON[count - 1 - index]


def ratio(read: Read, parts: list[tuple[str, str]], depth: str) -> float:
    """읽음의 레인지(parts를 합친 것, 소속 성향 가중 평균)가 기준보다 몇 배 넓은지."""
    def width(s):
        return sum(sum(map(combos, style_range(s, key, sub, depth=depth))) for key, sub in parts)
    base = width(BASELINE)
    total = sum(w for _, w in read.members)
    return sum(width(s) * w for s, w in read.members) / total / base if base else 1.0


def clamp(factor: float) -> float:
    """상대 배율 → 내 조정 배율: 제곱근으로 줄이고 FACTOR_LIMITS 안에 둔다."""
    return min(max(max(factor, 0.0) ** 0.5, FACTOR_LIMITS[0]), FACTOR_LIMITS[1])


def number(text: str, default, low: float):
    """BB 입력값. 숫자가 아니면 default, low~MAX_BB 범위로 자른다."""
    try:
        value = float(text)
    except ValueError:
        return default
    return min(max(value, low), MAX_BB) if value == value else default  # NaN은 버린다


def ante_factor(total: float) -> float:
    """앤티로 블라인드만 있을 때(1.5BB)보다 팟이 커진 만큼의 레인지 배율."""
    return ((1.5 + total) / 1.5) ** ANTE_EXPONENT


def dead_money(t: "Table") -> float:
    """보통 블라인드(0.5/1)보다 더 들어온 죽은 칩: 앤티와 0.5BB보다 큰 SB(10/10이면 0.5BB 더)."""
    return t.pot - sum(t.bets.values()) + t.sb - 0.5


# ── 액션 트리 ──────────────────────────────────────────────────────────────

@dataclass
class Table:
    """줄(line)을 따라 진행한 프리플랍 상태. bets는 이번 판에 낸 칩(블라인드 포함, 앤티 제외)."""
    seats: list[Seat]
    total: dict[str, float]  # 앤티를 낸 뒤 쓸 수 있는 스택
    bets: dict[str, float]
    pot: float  # 앤티를 포함한 팟
    to_call: float = 1.0  # 지금 맞춰야 하는 금액
    last_raise: float = 1.0  # 마지막 레이즈 증가분(최소 레이즈 계산용)
    raisers: list | None = None  # 레이즈한 자리 이름(순서대로, 오픈이 첫 번째)
    callers: list | None = None  # 마지막 레이즈 뒤에 콜한 자리(레이즈가 없으면 림퍼)
    acted: set | None = None
    folded: set | None = None
    called: dict | None = None  # 자리 → 콜할 때 받고 있던 레이즈 수(0이면 림프)
    sizing: tuple = ("auto", OPEN_BB, 3.5, 2.3)  # (방법, 커스텀 오픈 BB, 3벳 배수, 4벳 이후 배수)
    payouts: tuple = ()  # 등수별 상금(매장 게임은 바인권 매수). 있으면 올인 결정에 ICM을 쓴다
    field: tuple = ()  # 다른 테이블에 남은 사람들의 스택(BB). ICM은 이 테이블과 함께 계산한다
    icm_weight: float = 1.0  # ICM 비중(리엔트리할 수 있으면 낮다). 나머지는 칩 EV(칩 비율 × 상금 총액)
    sb: float = 0.5  # SB 크기(BB). 10/10처럼 BB와 같은 게임도 있다

    def live(self, name):  # 아직 행동할 수 있는 자리(폴드·올인 아님)
        return name not in self.folded and self.bets[name] < self.total[name]


def deal(seats: list[Seat], ante: str, sizing: tuple = ("auto", OPEN_BB, 3.5, 2.3), payouts: tuple = (),
         field: tuple = (), weight: float = 1.0, sb: float = 0.5) -> Table:
    """블라인드와 앤티를 낸 처음 상태. sb는 SB 크기(BB)다."""
    size = len(seats)
    antes = {s.name: min(s.stack, ANTES[ante][1](size, s.key == "BB")) for s in seats}
    total = {s.name: s.stack - antes[s.name] for s in seats}
    blinds = {0: 1.0, 1: sb} if size == 2 else {0: sb, 1: 1.0}  # 헤즈업은 0번이 BB, 1번이 버튼·SB
    bets = {s.name: min(total[s.name], blinds.get(s.index, 0.0)) for s in seats}
    return Table(seats, total, bets, sum(antes.values()) + sum(bets.values()), raisers=[], callers=[], acted=set(), folded=set(), called={},
                 sizing=sizing, payouts=payouts, field=field, icm_weight=weight, sb=sb)


def raise_name(level: int) -> str:
    """level번째 레이즈의 이름: 1 오픈, 2 3벳, 3 4벳, 4 5벳 …"""
    return "오픈" if level == 1 else f"{level + 1}벳"


def raise_size(t: Table, actor: Seat, depth: str) -> float:
    """레이즈 금액(to). 방법은 SIZINGS 설명을 따른다. 스택의 JAM_SHARE를 넘으면 올인으로 바꾼다."""
    if depth == PUSH:
        return t.total[actor.name]
    method, open_bb, three, four = t.sizing
    live = 3.5 if actor.key in ("CO", "BTN", "BTN/SB") else 4.5  # 라이브: 레이트 3.5배, 나머지 4.5배
    limpers = len(t.callers)
    if not t.raisers:
        if method == "live":
            to = live + limpers
        elif method == "mss":
            extra = 1.0 if OPENER_GROUP.get(actor.key) == "EP" else 0.5 if actor.key in ("LJ", "HJ") else 0.0
            to = t.pot + 3 + extra
        else:  # 자동·커스텀: open_bb는 커스텀 값이거나 자동 오픈(매장 게임이 정할 수 있다)
            to = open_bb + limpers
    else:
        last = next(s for s in t.seats if s.name == t.raisers[-1])
        ip = actor.index > last.index
        if len(t.raisers) == 1:
            times = {"live": live, "custom": three}.get(method, 3 if ip else 4)
            to = t.to_call * (times + len(t.callers))
        else:
            to = t.to_call * (four if method == "custom" else 2.2 if ip else 2.5)
    to = max(to, t.to_call + t.last_raise)
    if t.raisers and t.raisers[-1] != actor.name:
        # 레이저가 숏이면 이 레이즈가 그 스택의 큰 몫을 쓰게 한다: 레이저를 올인시키는 크기로(15BB 오프너에게는 3벳 15)
        cover = t.total[t.raisers[-1]]
        if cover > t.to_call and to >= JAM_SHARE * cover:
            to = max(cover, t.to_call + t.last_raise)
    return t.total[actor.name] if to >= JAM_SHARE * t.total[actor.name] else round(to, 1)


def options(t: Table, actor: Seat, depth: str) -> list[dict]:
    """행동할 자리가 고를 수 있는 액션: f 폴드, c 체크·콜, r 레이즈, a 올인."""
    name, bet, total = actor.name, t.bets[actor.name], t.total[actor.name]
    result = []
    if bet < t.to_call:
        result.append({"token": "f", "label": "폴드"})
    call = min(t.to_call, total)
    result.append({"token": "c", "to": call, "label": "체크" if call == bet else
                   ("림프" if not t.raisers else "콜") + f" {call:g}" + (" (올인)" if call == total else "")})
    others = [s.name for s in t.seats if s.name != name and t.live(s.name)]
    if total > t.to_call and others:  # 받을 사람이 남아 있어야 레이즈한다
        to = raise_size(t, actor, depth)
        if to < total:
            name_ = "레이즈" if not t.raisers and t.callers else raise_name(len(t.raisers) + 1)  # 림프 팟은 아이솔레이션
            result.append({"token": "r", "to": to, "label": f"{name_} {to:g}"})
        result.append({"token": "a", "to": total, "label": f"올인 {total:g}"})
    return result


def custom_raise(t: Table, actor: Seat, token: str) -> dict | None:
    """직접 넣은 레이즈('r2' = 2BB까지). 최소 레이즈 이상, 올인보다 작아야 하고 받을 사람이 남아 있어야 한다."""
    try:
        to = round(float(token[1:]), 1) if token[:1] == "r" else None
    except ValueError:
        return None
    others = [s.name for s in t.seats if s.name != actor.name and t.live(s.name)]
    if to is None or not others or f"r{to:g}" != token or not (t.to_call + t.last_raise <= to < t.total[actor.name]):
        return None
    name = "레이즈" if not t.raisers and t.callers else raise_name(len(t.raisers) + 1)
    return {"token": token, "to": to, "label": f"{name} {to:g}"}


def play(t: Table, line: list[str], depth_of) -> tuple[list[dict], Seat | None, str]:
    """줄을 따라 진행한다. (지나온 액션, 지금 행동할 자리, 끝났으면 그 설명). 맞지 않는 액션부터는 버린다."""
    order = [next(s for s in t.seats if s.index == i) for i in preflop_order(len(t.seats))]
    history, turn = [], 0
    while True:
        alive = [s for s in order if s.name not in t.folded]
        if len(alive) == 1:
            return history, None, f"{alive[0].name}이(가) 팟 {t.pot:g}BB를 가져갑니다"
        waiting = [s for s in order if t.live(s.name) and (s.name not in t.acted or t.bets[s.name] < t.to_call)]
        if not waiting or (len(waiting) == 1 and not any(t.live(s.name) for s in alive if s not in waiting)
                           and t.bets[waiting[0].name] >= t.to_call):
            return history, None, f"프리플랍 끝 · 팟 {t.pot:g}BB · 플랍: " + ", ".join(s.name for s in alive)
        while order[turn] not in waiting:
            turn = (turn + 1) % len(order)
        actor = order[turn]
        choices = {o["token"]: o for o in options(t, actor, depth_of(t, actor))}
        if len(history) < len(line) and line[len(history)] not in choices and (custom := custom_raise(t, actor, line[len(history)])):
            choices[custom["token"]] = custom
        if len(history) >= len(line) or line[len(history)] not in choices:
            return history, actor, ""
        token = line[len(history)]
        name, choice = actor.name, choices[token]
        label = choice["label"]
        if token == "f":
            t.folded.add(name)
        else:
            to = choice["to"]
            if to > t.to_call:  # 레이즈(올인 포함). 짧은 올인도 레이즈로 친다(단순화).
                t.last_raise = max(to - t.to_call, t.last_raise)
                t.to_call = to
                t.raisers.append(name)
                t.callers = []
                t.acted = set()
                if token == "a":
                    label = f"{raise_name(len(t.raisers))} 올인 {to:g}"
            elif to > t.bets[name] or not t.raisers:
                t.callers.append(name)
                t.called[name] = len(t.raisers)
            t.pot += to - t.bets[name]
            t.bets[name] = to
        t.acted.add(name)
        history.append({"seat": name, "token": token, "label": label})
        turn = (turn + 1) % len(order)


# ── 행동할 자리의 전략 ────────────────────────────────────────────────────

def node_table(path: str) -> tuple[frozenset, frozenset, frozenset]:
    """ranges.toml의 표 → (밸류 레이즈, 밸류가 아닌 레이즈(봇이 블러프로 올리는 핸드), 콜)."""
    data = RANGES
    for part in path.split("."):
        data = data[part]
    raise_ = parse(data.get("raise", ""))
    bluff = parse(data.get("bluff", "")) & raise_
    return raise_ - bluff, bluff, parse(data.get("call", ""))


def vs_3bet_side(opener: Seat, three_bettor: Seat) -> str:
    """오프너가 3벳을 받았을 때의 표 이름: 자기 오픈 레인지로 만든 자리별 표(봇과 같다)."""
    return vs_3bet_key(opener.key, "IP" if opener.index > three_bettor.index else "OOP")


def open_key(seat: Seat) -> tuple[str, str]:
    """첫 레이즈의 레인지 키. BB는 오픈 표가 없다(먼저 레이즈하면 림퍼 상대 아이솔레이션이다): 림퍼 상대 레이즈 표."""
    return ("open", seat.key) if seat.key in RANGES["open"] else ("limpers.raise", "")


def node(seat: Seat, raisers: list[str], callers: int, by_name: dict) -> tuple[str, str, float]:
    """seat이 raisers만큼 레이즈를 받았을 때 쓰는 표: (표 경로, 상황 이름, 오버콜 배율). 레이즈가 없으면 ('open', …)."""
    level = len(raisers)
    if level == 0:
        return "open", "오픈", 1.0
    mine = [i + 1 for i, n in enumerate(raisers) if n == seat.name]  # seat이 한 레이즈의 순번
    last, opener = by_name[raisers[-1]], by_name[raisers[0]]
    if level == 1:
        sub = vs_open_key(opener.key, seat.key)
        if callers:  # 콜러가 있으면 스퀴즈 표로 올리고(콜은 vs_open 표를 좁혀 쓴다)
            group = {"EP": "EP", "MP": "MP"}.get(sub.split(".")[0], "LATE")
            return f"squeeze.{group}|vs_open.{sub}", f"스퀴즈 (콜러 {callers}명)", OVERCALL_PER_CALLER ** callers
        return f"vs_open.{sub}", "오픈을 받음", 1.0
    if level == 2 and mine == [1]:
        return f"vs_3bet.{vs_3bet_side(seat, last)}", "3벳을 받음", 1.0
    if mine and mine[-1] == level - 1:
        return f"tree.{ {3: 'vs_4bet', 4: 'vs_5bet'}.get(level, 'vs_6bet') }", f"{level + 1}벳을 받음", 1.0
    return ("tree.cold_4bet" if level == 2 else "tree.cold_5bet"), f"콜드로 {level + 1}벳을 받음", 1.0


def node_sets(seat: Seat, raisers: list[str], callers: int, by_name: dict) -> tuple[frozenset, frozenset, frozenset]:
    """node의 표 → (밸류 레이즈, 밸류가 아닌 레이즈, 콜). 스퀴즈는 콜러 수만큼 좁힌다."""
    path, _, overcall = node(seat, raisers, callers, by_name)
    if path == "open":
        table, sub = open_key(seat)
        return (parse(RANGES["open"][sub]) if sub else parse(RANGES["limpers"]["raise"])), frozenset(), frozenset()
    if "|" in path:
        raise_path, call_path = path.split("|")
        value, bluff, _ = node_table(raise_path)
        per = SQUEEZE_PER_CALLER ** (callers - 1)
        return scale(value, per), bluff, scale(node_table(call_path)[2], overcall)
    return node_table(path)


def read_width(seat: Seat, level: int, raisers: list[str], by_name: dict, depth: str, part: str) -> float:
    """seat의 읽음이 level번째 레이즈를 받은 자리에서 기준보다 몇 배 넓게 part(raise·continue)하는지."""
    if level == 0:
        return ratio(seat.read, [open_key(seat)], depth)
    if level == 1:
        sub = vs_open_key(by_name[raisers[0]].key, seat.key)
        keys = [("vs_open.raise", sub)] + ([("vs_open.call", sub)] if part == "continue" else [])
        return ratio(seat.read, keys, depth)
    side = vs_3bet_side(seat, by_name[raisers[-1]])
    keys = [("vs_3bet.raise", side)] + ([("vs_3bet.call", side)] if part == "continue" else [])
    return ratio(seat.read, keys, depth)


def blocked(hand: str) -> tuple[str, str]:
    """핸드 클래스의 대표 카드 두 장(카드 제거 계산용)."""
    r1, r2 = hand[0], hand[1]
    return (r1 + "s", r2 + "h") if len(hand) == 2 or hand[2] == "o" else (r1 + "s", r2 + "s")


@cache
def live_combos(villain: str, hero: str) -> int:
    """hero가 대표 카드를 들고 있을 때 villain 핸드 클래스의 남은 콤보 수."""
    used = set(blocked(hero))
    r1, r2 = villain[0], villain[1]
    suits = "shdc"
    if len(villain) == 2:
        pairs = [(r1 + a, r2 + b) for i, a in enumerate(suits) for b in suits[i + 1:]]
    elif villain[2] == "s":
        pairs = [(r1 + x, r2 + x) for x in suits]
    else:
        pairs = [(r1 + a, r2 + b) for a in suits for b in suits if a != b]
    return sum(1 for p in pairs if not used & set(p))


def weight(hands, hero: str) -> float:
    return sum(live_combos(v, hero) for v in hands)


def equity_vs(hero: str, hands) -> float:
    if isinstance(hands, frozenset):  # 같은 레인지를 여러 번 묻는다(푸시·콜 레인지 맞추기)
        return equity_vs_cached(hero, hands)
    total = weight(hands, hero)
    return sum(live_combos(v, hero) * equity(hero, v) for v in hands) / total if total else 0.5


@lru_cache(maxsize=200_000)
def equity_vs_cached(hero: str, hands: frozenset) -> float:
    total = weight(hands, hero)
    return sum(live_combos(v, hero) * equity(hero, v) for v in hands) / total if total else 0.5


# ── 레인지 유형 ─────────────────────────────────────────────────────────────
# 이 자리가 폴드하지 않고 플레이하는 레인지(공격 + 수동)를 강한 핸드부터 세워, 그 안에서 한 액션 레인지(part)의 모양을 본다.
# - 캡드: 맨 위 NUT_BAND(넛츠급)를 CAP_COVER보다 적게 담는다. 그중 중간에 몰려 있으면 컨덴스드, 아래면 약한 쪽.
# - 리니어: 같은 크기의 맨 위 블록 밖 콤보가 LINEAR_OUT보다 적다(위에서부터 이어진다).
# - 폴러라이즈드: 레인지 안에 거의 비운 구간(틈)이 part 크기의 GAP배 이상이고 그 아래에도 콤보가 있다(중간은 다른 액션).
# - 머지드: 위에서부터 이어지지만 아래로 섞여 넓어진다(틈 없이).
# 기준값은 가정이다.
NUT_BAND = 0.15
CAP_COVER = 0.25
LINEAR_OUT = 0.15
GAP, GAP_FILL = 0.5, 0.2  # 틈 = part가 GAP_FILL 이하로만 담은 핸드가 이어진 구간


def range_shape(part: dict[str, float], active: dict[str, float], strength: dict[str, float]) -> str:
    """part·active는 핸드 → 콤보 수(빈도를 곱한 것), strength는 핸드 → 강도."""
    order = sorted((h for h in active if active[h] > 0), key=lambda h: -strength.get(h, 0.0))
    total, size = sum(active[h] for h in order), sum(part.get(h, 0.0) for h in order)
    if not total or not size:
        return ""
    begin, acc = {}, 0.0
    for h in order:
        begin[h] = acc / total
        acc += active[h]
    nut = [h for h in order if begin[h] < NUT_BAND]
    cover = sum(part.get(h, 0.0) for h in nut) / sum(active[h] for h in nut)
    if cover < CAP_COVER:
        mean = sum(part.get(h, 0.0) * (begin[h] + active[h] / total / 2) for h in order) / size
        return "컨덴스드(캡드)" if mean < 2 / 3 else "약한 쪽(캡드)"
    block = size / total
    if sum(part.get(h, 0.0) for h in order if begin[h] >= block) / size < LINEAR_OUT:
        return "리니어"
    last = max(i for i, h in enumerate(order) if part.get(h))  # part의 가장 약한 핸드까지에서 틈을 찾는다
    best = run = 0.0
    for h in order[:last]:
        if part.get(h, 0.0) <= GAP_FILL * active[h]:
            run += active[h]
            best = max(best, run)
        else:
            run = 0.0
    return "폴러라이즈드" if best >= GAP * size else "머지드"


def shape_text(strategy: dict, whole: dict[str, float], strength: dict[str, float], aggr: str, passive: str,
               bluff_share: int) -> str:
    """'레이즈: 폴러라이즈드 (블러프 30%) · 콜: 컨덴스드(캡드)'. strategy는 핸드 → (공격, 수동) 빈도, whole은 들고 있는 콤보 수."""
    active = {h: whole.get(h, 0.0) * (f[0] + f[1]) for h, f in strategy.items()}
    parts = []
    for k, word in ((0, aggr), (1, passive)):
        shape = range_shape({h: whole.get(h, 0.0) * f[k] for h, f in strategy.items()}, active, strength)
        if shape:
            parts.append(f"{word}: {shape}" + (f" (블러프 {bluff_share}%)" if k == 0 and bluff_share else ""))
    return " · ".join(parts)


# ── ICM ────────────────────────────────────────────────────────────────────
# 테이블의 자리들이 남은 사람 전부라고 본다(한 테이블). 올인으로 맞서는 결정만 ICM으로 다시 따져,
# 상금 기준으로 고른 레인지가 칩 기준으로 고른 레인지의 몇 배인지(배율)를 기존 레인지에 곱한다.

def outcomes(t: Table, hero: str, villain: str, bets: dict, pot: float) -> list[list[float]]:
    """hero가 (폴드, 올인 콜해서 이김, 짐) 했을 때 모든 자리의 스택. 폴드하면 팟은 villain이 가져간다."""
    names = [s.name for s in t.seats]
    left = {n: t.total[n] - bets[n] for n in names}
    eff = min(t.total[hero], t.total[villain])
    final = pot - bets[hero] - bets[villain] + 2 * eff
    fold, win, lose = dict(left), dict(left), dict(left)
    fold[villain] += pot
    win[hero], win[villain] = t.total[hero] - eff + final, t.total[villain] - eff
    lose[hero], lose[villain] = t.total[hero] - eff, t.total[villain] - eff + final
    return [[d[n] for n in names] for d in (fold, win, lose)]


def worth(t: Table, stacks: list[float], name: str, chips: bool) -> float:
    """그 자리의 가치: 칩 기준이면 칩, 아니면 ICM 상금 기댓값."""
    i = next(k for k, s in enumerate(t.seats) if s.name == name)
    if chips:
        return stacks[i]
    everyone = list(stacks) + list(t.field)  # 다른 테이블 사람도 같은 상금을 다툰다
    value = icm(everyone, list(t.payouts))[i]
    if t.icm_weight < 1:  # 리엔트리할 수 있으면 탈락 부담이 작다: 칩 EV(칩 비율 × 상금 총액)와 섞는다
        value = t.icm_weight * value + (1 - t.icm_weight) * stacks[i] / sum(everyone) * sum(t.payouts)
    return value


def need(t: Table, hero: str, villain: str, bets: dict, pot: float, chips: bool) -> float:
    """hero가 villain의 올인을 콜하는 데 필요한 에퀴티."""
    fold, win, lose = (worth(t, x, hero, chips) for x in outcomes(t, hero, villain, bets, pot))
    return (fold - lose) / (win - lose) if win > lose else 1.0


def callers(villain_range, req: float) -> frozenset:
    return frozenset(h for h in GRID_HANDS if equity_vs(h, villain_range) >= req)


def icm_call_factor(t: Table, actor: Seat, villain: str, villain_range) -> tuple[float, float, float]:
    """올인을 받았을 때 (콜 레인지 배율, ICM 필요 에퀴티, 칩 필요 에퀴티)."""
    req = {chips: need(t, actor.name, villain, t.bets, t.pot, chips) for chips in (False, True)}
    sizes = {chips: sum(map(combos, callers(villain_range, req[chips]))) for chips in req}
    return (sizes[False] / sizes[True] if sizes[True] else 1.0), req[False], req[True]


def push_setup(t: Table, actor: Seat, chips: bool):
    """푸시 계산에서 푸시 레인지와 상관없는 것: 뒤의 자리마다 (콜 필요 에퀴티, 내가 이길 때·질 때 가치), 폴드·스틸 가치.
    ICM 계산이 무거워 레인지를 맞추는 동안 한 번만 구한다."""
    me = actor.name
    bets = dict(t.bets) | {me: t.total[me]}
    pot = t.pot + t.total[me] - t.bets[me]
    behind = [s.name for s in t.seats if s is not actor and s.name not in t.folded and t.total[s.name] > t.bets[s.name]]
    names = [s.name for s in t.seats]
    rest = [t.total[n] - t.bets[n] for n in names]  # 폴드하면 블라인드를 잃고, 팟은 가장 많이 낸 다른 자리가 가져간다
    taker = max((n for n in names if n != me), key=lambda n: t.bets[n])
    rest[names.index(taker)] += t.pot
    steal = [t.total[n] - bets[n] for n in names]
    steal[names.index(me)] += pot
    people = []
    for v in behind:
        fold, win, lose = outcomes(t, v, me, bets, pot)
        people.append((need(t, v, me, bets, pot, chips), worth(t, lose, me, chips), worth(t, win, me, chips)))
    return people, worth(t, rest, me, chips), worth(t, steal, me, chips)


def push_margins(setup, push_range) -> dict[str, float]:
    """먼저 올인할 때 핸드마다 (푸시 EV − 폴드 EV). 뒤의 자리는 push_range를 상대로 필요 에퀴티 이상이면 콜하고,
    처음 콜한 사람과만 맞선다고 본다(오버콜은 없다고 본다). 뒤에 남은 사람 수·스택·블라인드·앤티가 들어가 자리마다 달라진다."""
    base, fold_value, steal_value = setup
    people = [(callers(push_range, req), won, lost) for req, won, lost in base]
    margins = {}
    for h in GRID_HANDS:
        ev, before = 0.0, 1.0
        for call, won, lost in people:
            held = weight(GRID_HANDS, h)
            p = weight(call, h) / held if held else 0.0
            if p:
                eq = equity_vs(h, call)
                ev += before * p * (eq * won + (1 - eq) * lost)
            before *= 1 - p
        margins[h] = ev + before * steal_value - fold_value
    return margins


PUSH_ROUNDS = 8  # 푸시 레인지 ↔ 뒤의 콜 레인지를 이만큼 주고받아 맞춘다


PUSH_MEMO: dict = {}  # 같은 테이블 상태의 푸시 레인지(줄을 처음부터 다시 따라갈 때 같은 계산을 되풀이한다)


def push_range(t: Table, actor: Seat, start, chips: bool) -> frozenset:
    key = (actor.name, chips, start, round(t.pot, 2), t.payouts, t.field, t.icm_weight, frozenset(t.folded or ()),
           tuple((s.name, round(t.total[s.name], 2), round(t.bets[s.name], 2)) for s in t.seats))
    if key not in PUSH_MEMO:
        if len(PUSH_MEMO) > 5000:
            PUSH_MEMO.clear()
        PUSH_MEMO[key] = fit_push(t, actor, start, chips)
    return PUSH_MEMO[key]


def fit_push(t: Table, actor: Seat, start, chips: bool) -> frozenset:
    """푸시 레인지: start(기본 표)에서 시작해, 뒤의 콜 레인지에 맞춰 푸시 EV가 폴드보다 큰 핸드를 고르기를 몇 번 되풀이한다.
    고정 표를 배율로 줄이지 않으므로 자리(뒤에 남은 사람)와 스택에 따라 달라지고, 핸드 순서는 올인 EV로 정해진다."""
    # 한 번에 바꾸면 '넓게 푸시 → 넓게 콜 → 좁게 푸시 → 좁게 콜…'로 흔들리므로, 크기는 새로 고른 쪽으로 1/2, 1/3, 1/4…만큼만
    # 옮기고(점점 작게: 수렴한다), 그 크기만큼 (푸시 EV − 폴드 EV)가 큰 핸드부터 채운다(핸드 순서는 올인 EV가 정한다)
    hands, setup = start, push_setup(t, actor, chips)
    for k in range(PUSH_ROUNDS):
        margins = push_margins(setup, hands)
        size = sum(map(combos, hands))
        target = size + (sum(combos(h) for h, m in margins.items() if m > 0) - size) / (k + 2)
        picked, total = [], 0
        for h in sorted(margins, key=margins.get, reverse=True):
            if total >= target or margins[h] <= 0 and total > 0 and total + combos(h) / 2 > target:
                break
            picked.append(h)
            total += combos(h)
        hands = frozenset(picked)
    return hands  # 수렴한 레인지(경계의 몇 핸드는 마지막 콜 레인지 기준 EV가 0 근처다)


@dataclass
class Responder:
    """내 레이즈를 받을 자리 하나: 지금 들고 있을 레인지와, 내 레이즈를 받고 다시 올리는·콜하는 레인지."""
    seat: Seat
    range: frozenset
    reraise: frozenset
    call: frozenset


def responders(t: Table, actor: Seat, depth: str) -> list[Responder]:
    """내가 레이즈하면 행동할 자리들. 레인지는 이 줄에서 한 액션으로 정하고 읽음으로 넓히거나 좁힌다."""
    by_name = {s.name: s for s in t.seats}
    after = t.raisers + [actor.name]
    result = []
    for s in t.seats:
        if s is actor or s.name in t.folded or t.bets[s.name] >= t.total[s.name]:
            continue
        if s.name in t.raisers:  # 마지막으로 레이즈한 자리의 레이즈 레인지(밸류 + 봇이 블러프로 올리는 핸드)
            k = len(t.raisers) - 1 - t.raisers[::-1].index(s.name)
            value, bluff, _ = node_sets(s, t.raisers[:k], 0, by_name)
            held = scale(value | bluff, read_width(s, k, t.raisers[:k], by_name, depth, "raise"))
        elif s.name in t.called:  # 콜한 자리의 콜 레인지(림프면 림프 레인지)
            level = t.called[s.name]
            if level == 0:
                held = parse(RANGES["limp"]["call"])
            else:
                held = node_sets(s, t.raisers[:level], 0, by_name)[2]
        else:  # 아직 돈을 넣지 않은 자리(블라인드 포함)는 아무 핸드나 들고 있다
            held = frozenset(GRID_HANDS)
        value, bluff, call = node_sets(s, after, 0, by_name)
        keep = read_width(s, len(after), after, by_name, depth, "continue")
        reraise = scale(value | bluff, keep) & held
        result.append(Responder(s, held, reraise, scale(call, keep) & held - reraise))
    return result


def playability(hand: str) -> float:
    """실현율 배율. 페어는 1."""
    if len(hand) == 2:
        return 1.0
    gap = RANKS.index(hand[1]) - RANKS.index(hand[0]) - 1
    return (SUITED if hand.endswith("s") else OFFSUIT) * GAP_PLAY.get(gap, GAP_WIDE)


def soft_fill(evs: dict[str, float], target: float, tau: float) -> dict[str, float]:
    """EV가 0보다 큰 핸드에 빈도 = 시그모이드((EV − θ) ÷ τ)를 주고, 콤보 수 합이 target이 되도록 θ를 맞춘다.
    EV가 경계(θ)에 가까운 핸드일수록 빈도를 섞는다. MIN_FREQ 미만은 뺀다(그만큼 합이 조금 줄어든다)."""
    pos = {h: ev for h, ev in evs.items() if ev > 0}
    if not pos or target <= 0:
        return {}

    def freqs(theta):
        return {h: 1 / (1 + math.exp(-max(-50.0, min(50.0, (ev - theta) / tau)))) for h, ev in pos.items()}
    lo, hi = min(pos.values()) - 20 * tau, max(pos.values()) + 20 * tau
    for _ in range(50):
        mid = (lo + hi) / 2
        if sum(combos(h) * f for h, f in freqs(mid).items()) > target:
            lo = mid
        else:
            hi = mid
    return {h: round(f, 2) for h, f in freqs((lo + hi) / 2).items() if f >= MIN_FREQ}


def facing(t: Table, people: list) -> "Responder | None":
    """내 레이즈와 맞설 사람: 마지막 레이저, 레이저가 없으면(오픈) 계속하는 레인지가 가장 넓은 자리(보통 BB)."""
    if not people:
        return None
    last = next((r for r in people if t.raisers and r.seat.name == t.raisers[-1]), None)
    return last or max(people, key=lambda r: sum(map(combos, r.reraise | r.call)))


def raise_ev(hand: str, t: Table, actor: Seat, to: float, jam: bool, people: list[Responder]) -> float:
    """hand로 to까지 레이즈했을 때의 EV(BB, 폴드 = 0 기준). 받는 사람이 여럿이면 마지막 레이저와 맞선다고 본다."""
    risk = to - t.bets[actor.name]
    fold_all = 1.0
    for r in people:
        held = weight(r.range, hand)
        fold_all *= 1 - (weight(r.reraise | r.call, hand) / held if held else 0)
    main = facing(t, people)
    if main is None:
        return t.pot
    cont = weight(main.reraise | main.call, hand)
    if not cont:
        return fold_all * t.pot
    calls = main.reraise | main.call if jam else main.call  # 올인이면 다시 올릴 수 없어 계속하면 모두 콜이다
    p_call = weight(calls, hand) / cont
    p_reraise = 1 - p_call
    called_pot = t.pot + risk + min(to, t.total[main.seat.name]) - t.bets[main.seat.name]
    realize = 1.0 if jam else AGGRESSOR_REALIZATION["IP" if actor.index > main.seat.index else "OOP"] * playability(hand)
    return fold_all * t.pot + (1 - fold_all) * (p_call * (equity_vs(hand, calls) * realize * called_pot - risk)
                                                 - p_reraise * risk)


def call_ev(hand: str, t: Table, actor: Seat, main: Responder) -> float:
    """hand로 지금 레이즈를 콜했을 때의 EV(BB, 폴드 = 0 기준). 레이저의 레인지와 플랍을 본다고 보고, 뒤의 스퀴즈는 셈하지 않는다."""
    to_call = max(t.bets.values()) - t.bets[actor.name]
    realize = REALIZATION["IP" if actor.index > main.seat.index else "OOP"] * playability(hand)
    return equity_vs(hand, main.range) * realize * (t.pot + to_call) - to_call


def jam_range(t: Table, last: Seat, k: int, by_name: dict, depth: str) -> frozenset:
    """k번째 레이즈로 올인한 last의 레인지. 오픈 올인은 푸시 레인지, 얕은 스택의 3벳 올인은 3벳에 리쉬브 레인지를 더한다
    (split_shoves가 오픈할 때 받는다고 본 레인지와 같다). 읽음으로 넓히거나 좁힌다."""
    if k == 1 and last.key == "SB" and t.called.get(last.name) == 0:
        return LIMP_JAM  # 림프 셔브
    if k == 0:
        steal = last.key == "SB" and all(s.name in t.folded for s in t.seats if s.index < last.index)
        hands = parse(RANGES["short"]["push_sb" if steal else "push"])
    else:
        value, bluff, _ = node_sets(last, t.raisers[:k], 0, by_name)
        hands = value | bluff
        if k == 1 and t.total[last.name] <= RESHOVE_BB:
            opener = by_name[t.raisers[0]].key
            group = OPENER_GROUP[opener] if OPENER_GROUP.get(opener) in ("EP", "MP") else "LATE"
            hands |= parse(RANGES["reshove"][group])
    return scale(hands, read_width(last, k, t.raisers[:k], by_name, depth, "raise"))


def jam_price(t: Table, actor: Seat) -> float:
    """올인을 콜하는 가격: 콜 금액 ÷ 콜한 뒤 팟. 내 스택보다 큰 올인은 내가 맞출 수 있는 만큼만 센다."""
    top = max(t.bets.values())
    matched = min(top, t.total[actor.name])
    to_call = matched - t.bets[actor.name]
    pot = t.pot - sum(max(0.0, b - matched) for b in t.bets.values())
    return to_call / (pot + to_call) if to_call > 0 else 0.0


def weakest(hands) -> frozenset:
    """Chen 점수가 가장 낮은 핸드들(레인지의 경계)."""
    if not hands:
        return frozenset()
    low = min(map(chen, hands))
    return frozenset(h for h in hands if chen(h) == low)


def mix(value, call) -> dict[str, tuple[float, float]]:
    """핸드 → (레이즈 빈도, 콜 빈도). 밸류의 가장 약한 쪽은 레이즈와 콜, 콜의 가장 약한 쪽은 콜과 폴드를 섞는다."""
    strategy = {}
    call_edge, value_edge = weakest(call), weakest(value)
    for hand in call:
        strategy[hand] = (0.0, CALL_EDGE_FREQ if hand in call_edge and len(call) > 3 else 1.0)
    for hand in value:
        edge = hand in value_edge and call and len(value) > 2
        strategy[hand] = (VALUE_EDGE_FREQ, 1 - VALUE_EDGE_FREQ) if edge else (1.0, 0.0)
    return strategy


def icm_note(t: Table, actor: Seat, last: Seat, shove, notes: list, details: list) -> float:
    """올인을 받았을 때의 ICM 콜 배율을 구하고 설명을 붙인다."""
    f, req, chip = icm_call_factor(t, actor, last.name, shove)
    notes.append(f"ICM 콜 ×{f:.2f}")
    details.append(f"ICM: 콜에 필요한 에퀴티 {req:.0%} (칩 기준 {chip:.0%}) → 콜 ×{f:.2f}")
    return f


def shallow(t: Table, actor: Seat) -> float:
    """유효스택(BB): 내 스택과, 레이저가 있으면 레이저 가운데 가장 큰 스택, 없으면 폴드하지 않은 상대 가운데 가장 큰 스택 중 작은 쪽."""
    others = [t.total[n] for n in t.raisers] or [t.total[s.name] for s in t.seats if s is not actor and s.name not in t.folded]
    return min(t.total[actor.name], max(others)) if others else t.total[actor.name]


def shove_band(t: Table, actor: Seat, depth: str) -> bool:
    """셔브 구간(SHOVE_BB 설명)인가."""
    return depth == "short" and shallow(t, actor) <= SHOVE_BB


def split_jams(t: Table, actor: Seat, strategy: dict, raise_option: dict, people: list[Responder],
               jam_ev, other_ev) -> dict:
    """레이즈를 핸드마다 작은 레이즈와 올인으로 나눈다: 핸드 → (공격 빈도, 콜 빈도, 공격 중 올인 비율).
    다시 올리는 것(리쉬브·4벳 올인)을 받고 올인 콜이 폴드보다 나은 핸드는 작은 레이즈로 둔다(레이즈·콜: 다시 올리게 둔다).
    나머지는 올인 EV(jam_ev)가 0보다 크면 작은 레이즈·폴드나 콜의 EV(other_ev)와의 차이로 올인 비율을 섞는다
    (시그모이드, 폭은 PRE_MIX). 레이즈하지 않던 핸드도 올인이 낫다면 올인으로 바꾼다."""
    tau = PRE_MIX * t.pot
    main = facing(t, people)
    to, bet = raise_option["to"], t.bets[actor.name]
    eff = min(t.total[actor.name], t.total[main.seat.name])
    final = t.pot - bet - t.bets[main.seat.name] + 2 * eff  # 다시 올린 올인을 콜했을 때 팟
    result = {}
    for h in GRID_HANDS:
        r, c = strategy.get(h, (0.0, 0.0))[:2]
        m = jam_ev(h)
        stand = main.reraise and equity_vs(h, main.reraise) * final - (eff - bet) >= -(to - bet)
        if m > 0 and not stand:
            gap = (m - max(other_ev(h, r, c), 0)) / tau
            jam = 1 / (1 + math.exp(-max(-50.0, min(50.0, gap))))
        else:
            jam = 0.0
        total = max(r, jam)
        if total < MIN_FREQ:
            total = 0.0
        call = min(c, 1 - total)
        if total or call:
            result[h] = (round(total, 2), round(call, 2), round(jam / total, 2) if total else 0.0)
    return result


def jam_size(strategy: dict, part: bool) -> float:
    """공격 중 올인(part) 또는 작은 레이즈의 비율(전체 핸드의 %)."""
    return sum(combos(h) * f[0] * (f[2] if part else 1 - f[2]) for h, f in strategy.items() if len(f) > 2) / 13.26


def split_shoves(t: Table, actor: Seat, depth: str, strategy: dict, raise_option: dict, ante_f: float,
                 notes: list, details: list) -> dict:
    """셔브 구간의 오픈: 미니 레이즈와 오픈 셔브(푸시폴드 계산)로 나눈다(split_jams)."""
    # 받는 쪽은 얕은 스택이라 3벳 대신 리쉬브 레인지로도 다시 올린다(봇의 RESHOVE_BB와 같다)
    group = OPENER_GROUP[actor.key] if OPENER_GROUP.get(actor.key) in ("EP", "MP") else "LATE"
    reshove = parse(RANGES["reshove"][group])
    people = [Responder(r.seat, r.range, r.reraise | (reshove & r.range), r.call - reshove)
              for r in responders(t, actor, depth)]
    pushes = push_range(t, actor, scale(parse(RANGES["short"]["push"]), ante_f), True)
    margins = push_margins(push_setup(t, actor, True), pushes)
    to = raise_option["to"]
    result = split_jams(t, actor, strategy, raise_option, people, margins.get,
                        lambda h, r, c: raise_ev(h, t, actor, to, False, people))
    notes.append(f"셔브 구간: 미니 레이즈 {jam_size(result, False):.0f}% · 오픈 셔브 {jam_size(result, True):.0f}%")
    details.append(f"셔브 구간(유효 {SHOVE_BB}BB 이하): 리쉬브({facing(t, people).seat.name}의 다시 올리는 레인지)를 받고 "
                   "콜할 핸드는 미니 레이즈로 열고, 나머지는 미니 레이즈·폴드와 오픈 셔브(푸시폴드 계산)의 EV를 비교해 "
                   "나은 쪽으로 연다. 차이가 작으면 섞는다")
    return result


def split_three_bets(t: Table, actor: Seat, depth: str, strategy: dict, raise_option: dict, total: float,
                     notes: list, details: list) -> dict:
    """유효스택 THREE_BET_JAM_BB 이하에서 오픈을 받았을 때: 3벳을 작은 3벳과 3벳 올인으로 나눈다(split_jams).
    올인하지 않으면 작은 3벳 뒤 4벳에 폴드하거나(레이즈하던 핸드), 콜한다(콜하던 핸드)."""
    people = responders(t, actor, depth)
    main = facing(t, people)
    to = raise_option["to"]

    def other(h, r, c):
        return max(raise_ev(h, t, actor, to, False, people) if r else 0.0, call_ev(h, t, actor, main) if c else 0.0)
    result = split_jams(t, actor, strategy, raise_option, people,
                        lambda h: raise_ev(h, t, actor, total, True, people), other)
    notes.append(f"3벳 {jam_size(result, False):.0f}% · 3벳 올인 {jam_size(result, True):.0f}%")
    details.append(f"유효 {THREE_BET_JAM_BB}BB 이하: {main.seat.name}의 4벳(올인)에 콜할 핸드는 작은 3벳으로, 나머지는 3벳 올인 EV와 "
                   "작은 3벳·폴드나 콜의 EV를 비교해 나은 쪽으로 나눈다. 차이가 작으면 섞는다")
    return result


def strategy_for(t: Table, actor: Seat, depth: str, ante_f: float):
    """(핸드 → (레이즈, 콜) 빈도, 블러프 핸드, 블러프 후보의 레이즈 EV, 화면용 짧은 설명, 자세한 설명, 상황 이름)."""
    by_name = {s.name: s for s in t.seats}
    level = len(t.raisers)
    acts = options(t, actor, depth)
    raise_option = next((o for o in acts if o["token"] == "r"), None) or next((o for o in acts if o["token"] == "a"), None)
    last = by_name[t.raisers[-1]] if t.raisers else None
    facing_jam = last is not None and t.bets[last.name] >= t.total[last.name]
    notes, details = [], []

    if depth == PUSH:
        if level == 0:
            start = scale(parse(RANGES["short"]["push"]), ante_f)
            hands = push_range(t, actor, start, True)  # 칩 기준(자리·스택에 따라)
            if t.payouts:
                chip = hands
                hands = push_range(t, actor, chip, False)  # 상금(ICM) 기준
                f = sum(map(combos, hands)) / sum(map(combos, chip)) if chip else 1.0
                notes.append(f"ICM 푸시 ×{f:.2f}")
                details.append(f"ICM: 상금 기준 푸시 레인지가 칩 기준의 {f:.2f}배 → 푸시 ×{f:.2f}")
            return {h: (1.0, 0.0) for h in hands}, frozenset(), {}, notes, ["푸시폴드: 레이즈는 올인"] + details, "푸시폴드"
        hands = scale(parse(RANGES["short"]["call"]), ante_f)
        if t.payouts and facing_jam:
            shove = scale(parse(RANGES["short"]["push" if level == 1 else "call"]), ante_f)
            # 줄이거나 늘리는 순서는 셔브 레인지 상대 올인 에퀴티(Chen 순서는 수딧 커넥터를 올인에서 과하게 높인다)
            order = sorted(GRID_HANDS, key=lambda h: -equity_vs(h, shove))
            hands = scale(hands, icm_note(t, actor, last, shove, notes, details), order)
        jam = raise_option is not None and not facing_jam
        return ({h: (1.0, 0.0) if jam else (0.0, 1.0) for h in hands}, frozenset(), {}, notes,
                ["푸시폴드: 레이즈를 받으면 올인, 올인을 받으면 콜"], "푸시폴드")
    D = DEPTHS[depth]

    if level == 0:
        if t.callers:  # 림퍼가 있으면 아이솔레이션(BB는 나머지를 체크)
            value = scale(parse(RANGES["limpers"]["raise"]), D["open"] * ante_f)
            strategy = {h: (1.0, 0.0) for h in value}
            if actor.key == "BB":
                strategy = {h: strategy.get(h, (0.0, 1.0)) for h in GRID_HANDS}
            return strategy, frozenset(), {}, notes, details, "림프 팟"
        behind = [s for s in t.seats if s.name != actor.name and s.name not in t.folded and s.name not in t.acted]
        factor = 1.0
        if behind:  # 뒤에 남은 사람들이 좁게 막으면 넓게 훔치고, 넓게 막으면 좁힌다
            defend = sum(ratio(s.read, [("vs_open.raise", vs_open_key(actor.key, s.key)),
                                        ("vs_open.call", vs_open_key(actor.key, s.key))], depth) for s in behind) / len(behind)
            factor = clamp(1 / max(defend, 0.01))
            notes.append(f"뒤 {len(behind)}명 상대: 오픈 ×{factor:.2f}")
            details.append(f"뒤에 남은 {len(behind)}명의 디펜스가 기준의 {defend:.2f}배 → 오픈 ×{factor:.2f}")
        hands = scale(parse(RANGES["open"][actor.key]), D["open"] * factor * ante_f)
        edge = weakest(hands)
        strategy = {h: (OPEN_EDGE_FREQ if h in edge else 1.0, 0.0) for h in hands}
        bluff, evs = (add_bluffs(t, actor, depth, strategy, hands, raise_option, notes, details, keep_size=True)
                      if raise_option else (frozenset(), {}))
        if shove_band(t, actor, depth) and raise_option and raise_option["token"] == "r":
            strategy = split_shoves(t, actor, depth, strategy, raise_option, ante_f, notes, details)
            if actor.key == "SB":  # 림프 셔브: 일부를 림프로 돌리고, BB가 아이솔레이션 레이즈하면 올인한다
                strategy = {h: (f[0] * (1 - SB_LIMP_JAM), SB_LIMP_JAM, *f[2:]) if h in LIMP_JAM else f
                            for h, f in strategy.items()}
                notes.append(f"림프 셔브 {100 * SB_LIMP_JAM:.0f}%")
                details.append(f"림프 셔브: 림프 셔브 레인지는 {100 * SB_LIMP_JAM:.0f}%를 림프하고, BB가 아이솔레이션 레이즈하면 "
                               "올인한다(트랩과 올인에 강한 핸드를 섞어 SB 림프를 보호한다)")
            return strategy, bluff, evs, notes, details, "오픈 · 셔브 구간"
        return strategy, bluff, evs, notes, details, "오픈"

    if (level == 1 and actor.key == "SB" and t.called.get(actor.name) == 0 and not facing_jam and raise_option
            and shove_band(t, actor, depth)):
        jam = (1.0, 0.0, 1.0) if raise_option["token"] == "r" else (1.0, 0.0)
        return ({h: jam for h in LIMP_JAM}, frozenset(), {}, notes,
                ["림프 셔브: 림프한 SB는 BB의 아이솔레이션 레이즈에 림프 셔브 레인지로 올인한다"], "림프 셔브")

    # 레이즈를 받았다. 밸류·콜은 기준 표에서, 넓게 공격하는 상대에게는 넓게 받는다.
    _, name, _ = node(actor, t.raisers, len(t.callers), by_name)
    value, _, call = node_sets(actor, t.raisers, len(t.callers), by_name)
    if level == 1:
        value, call = scale(value, D["raise"] * ante_f), scale(call, D["call"] * ante_f)
    else:
        value, call = scale(value, D["raise"]), scale(call, D["call"])
    k = len(t.raisers) - 1
    width = read_width(last, k, t.raisers[:k], by_name, depth, "raise")
    call_f = clamp(width)
    call = scale(call, call_f)
    if level >= 2:
        value = scale(value, call_f)
    notes.append(f"{last.name}({last.read.label}) 상대: 콜 ×{call_f:.2f}")
    details.append(f"{last.name}({last.read.label})의 레이즈 폭이 기준의 {width:.2f}배 → 콜 ×{call_f:.2f}")
    if facing_jam:  # 올인을 받으면 다시 올릴 수 없다: 올인한 레인지 상대 에퀴티가 팟 오즈 이상이면 콜
        shove = jam_range(t, last, k, by_name, depth)
        price = jam_price(t, actor)
        call = frozenset(h for h in GRID_HANDS if equity_vs(h, shove) >= price)
        if t.payouts:
            call = scale(call, icm_note(t, actor, last, shove, notes, details))
        details.append(f"올인을 받아 다시 올릴 수 없습니다: {last.name}의 올인 레인지 상대 에퀴티가 팟 오즈 {100 * price:.0f}% "
                       "이상이면 콜, 나머지는 폴드")
        return {h: (0.0, 1.0) for h in call}, frozenset(), {}, notes, details, name + " · 올인"
    if raise_option is None:  # 다시 올릴 칩이 없다: 밸류는 콜
        call = value | (call if level >= 3 else frozenset())
        details.append("다시 올릴 수 없습니다: 밸류는 콜, 나머지는 폴드")
        return {h: (0.0, 1.0) for h in call}, frozenset(), {}, notes, details, name + " · 올인"

    strategy = mix(value, call - value)
    bluff, evs = add_bluffs(t, actor, depth, strategy, value | call, raise_option, notes, details)
    if level == 1 and raise_option["token"] == "r" and shallow(t, actor) <= THREE_BET_JAM_BB:  # 얕으면 3벳을 작은 3벳과 올인으로 나눈다
        strategy = split_three_bets(t, actor, depth, strategy, raise_option, t.total[actor.name], notes, details)
    return strategy, bluff, evs, notes, details, name


def add_bluffs(t: Table, actor: Seat, depth: str, strategy: dict, taken, raise_option: dict, notes: list, details: list,
               keep_size: bool = False):
    """블러프: taken(밸류·콜)이 아닌 모든 핸드의 레이즈 EV를 계산해 0보다 큰 핸드를 후보로 두고,
    받는 사람의 팟 오즈만큼의 블러프 비율(균형)까지 EV가 높은 후보부터 strategy에 채운다. (블러프 핸드, 후보 EV).
    keep_size면(오픈) 레인지를 넓히지 않고, 모든 핸드를 레이즈 EV로 섞어 기준 표 크기만큼 연다."""
    people = responders(t, actor, depth)
    jam = raise_option["token"] == "a"
    to = raise_option["to"]
    main = facing(t, people)
    if main is None:
        return frozenset(), {h: raise_ev(h, t, actor, to, jam, people) for h in GRID_HANDS if h not in taken}
    to_call = min(to, t.total[main.seat.name]) - t.bets[main.seat.name]
    share = to_call / (t.pot + to - t.bets[actor.name] + to_call)  # 받는 사람의 팟 오즈 = 균형 블러프 비율
    before = sum(combos(h) * f[0] for h, f in strategy.items())
    original = frozenset(strategy)
    tau = PRE_MIX * t.pot
    if keep_size:  # 오픈: 모든 핸드를 레이즈 EV로 섞어 기준 표 크기만큼 연다(표 밖에서 들어온 핸드가 블러프)
        all_evs = {h: raise_ev(h, t, actor, to, jam, people) for h in GRID_HANDS}
        strategy.clear()
        strategy.update({h: (f, 0.0) for h, f in soft_fill(all_evs, before, tau).items()})
        evs = {h: ev for h, ev in all_evs.items() if h not in original}
    else:  # 밸류·콜이 아닌 후보를 레이즈 EV로 섞어 팟 오즈만큼의 블러프를 넣는다
        evs = {h: raise_ev(h, t, actor, to, jam, people) for h in GRID_HANDS if h not in taken}
        # 콜이 레이즈보다 나은 핸드(KJs·ATs처럼 콜로도 잘 풀리는 핸드)는 블러프 후보에서 뺀다: 핸드마다 EV가 가장 큰 액션을 고른다
        pool = {h: ev for h, ev in evs.items() if not t.raisers or call_ev(h, t, actor, main) < ev}
        strategy.update({h: (f, 0.0) for h, f in soft_fill(pool,
                                                           before * share / (1 - share), tau).items()})
    bluff = frozenset(h for h, f in strategy.items() if h not in original and f[0])
    candidates = sum(ev > 0 for ev in evs.values())
    fold_all = 1.0
    for r in people:
        fold_all *= 1 - (sum(map(combos, r.reraise | r.call)) / sum(map(combos, r.range)) if r.range else 0)
    notes.append(f"모두 폴드 {fold_all:.0%} · 블러프 후보 {candidates}개 중 {len(bluff)}개")
    details.append(f"{raise_option['label']}에 받는 {len(people)}명이 모두 폴드할 확률 {fold_all:.0%}(카드 제거 전). "
                   f"밸류·콜이 아닌 {len(evs)}개 핸드 가운데 레이즈 EV가 0보다 큰 후보 {candidates}개를, "
                   f"받는 사람({main.seat.name})의 팟 오즈({share:.0%})만큼의 블러프 비율까지 EV에 따라 빈도를 섞어 넣었다"
                   + (" (오픈은 모든 핸드를 EV로 섞어 기준 표 크기만큼 연다)." if keep_size else "."))
    return bluff, evs


GRID_HANDS = [hand for row in GRID for hand in row]


def line_ranges(seats: list[Seat], ante: str, line: list[str], depth_of, sizing: tuple,
                payouts: tuple = (), field: tuple = (), weight: float = 1.0, sb: float = 0.5) -> dict[str, dict[str, float]]:
    """줄을 처음부터 다시 따라가며, 자리마다 고른 액션의 모델 빈도를 곱해 남은 레인지(핸드 → 비중)를 만든다.

    모델이 그 액션을 0%로 보는 경우(예: 모델 밖의 콜)는 그 결정은 레인지를 좁히지 않는다.
    """
    weights = {s.name: dict.fromkeys(GRID_HANDS, 1.0) for s in seats}
    for i, token in enumerate(line):
        t = deal(seats, ante, sizing, payouts, field, weight, sb)
        _, actor, _ = play(t, line[:i], depth_of)
        if actor is None or token == "f":
            continue
        depth = depth_of(t, actor)
        ante_total = dead_money(t)
        strategy = strategy_for(t, actor, depth, ante_factor(ante_total) if len(t.raisers) <= 1 else 1.0)[0]
        part = 0 if token[0] in "ra" else 1  # r2처럼 직접 넣은 레이즈도 레이즈
        if not t.raisers and token == "c" and actor.key != "BB" and not any(f[1] for f in strategy.values()):
            # 모델에 림프가 없으면(림프 셔브 밖) 림프 레인지로 본다
            freq = {h: 1.0 for h in parse(RANGES["limp"]["call"])}
        else:
            freq = {h: f[part] * (f[2] if token == "a" else 1 - f[2]) if part == 0 and len(f) > 2 else f[part]
                    for h, f in strategy.items()}  # 셔브 구간의 오픈은 공격을 미니 레이즈와 올인으로 나눈다
            freq = {h: v for h, v in freq.items() if v}
        if freq:
            weights[actor.name] = {h: w * freq.get(h, 0.0) for h, w in weights[actor.name].items()}
    return weights


def range_view(query: str) -> dict:
    """레인지 표 페이지에 줄 데이터.

    query 예: size=9&start=100&ante=bb&early=17&buyin=rebuy&times=3&late=UTG&line=f,f,r,r,c,a
              &stack=CO:40&lock=CO:NIT:ACE_MAGNET,TILTER
    line은 UTG(헤즈업은 버튼)부터 차례로 고른 액션이다: f 폴드, c 체크·콜, r 레이즈(크기는 자동), a 올인.
    early는 얼리칩(일찍 입장하면 더 받는 칩, BB), late는 얼리칩을 못 받은(늦게 들어온) 자리,
    stack은 현재 스택을 직접 정한 자리, lock은 자리의 읽음이다. crowd는 읽음을 정하지 않은 자리에 쓸 필드(분류나 BASELINE)다.
    board는 보드 칸('As,K?,??')이고, 프리플랍이 끝나 플랍을 본 자리들의 레인지를 그 보드에서 비교한다.
    focus는 그때 차트에 보일 자리다. sb는 SB 크기(BB, 기본 0.5)이고 매장 게임을 고르면 그 레벨의 SB/BB로 정한다. sizing은 레이즈 크기 방법(SIZINGS)이고 custom이면 c_open(BB)·c_three·c_four(배수)를 쓴다.
    hold는 그 자리가 들고 있다고 정한 핸드('CO:AKs,AQs')나 무늬까지 정한 콤보('CO:AhKh,AdKd')다.
    정하지 않은 자리는 모른다고 보고 모델 레인지를 쓴다.
    post는 프리플랍 뒤 액션이다: x 체크, b<금액> 벳·레이즈(그 스트리트 합계 BB), c 콜, f 폴드, a 올인.
    보드 카드를 정확히 고른 스트리트까지만 진행하고, view는 차트에 볼 벳 크기(옵션 토큰)다.
    """
    qs = parse_qs(query)
    params = {k: v[-1] for k, v in qs.items()}
    size = int(params["size"]) if params.get("size") in [str(n) for n in TABLE_SIZES] else 9
    start = int(params["start"]) if params.get("start") in [str(n) for n in START_STACKS] else 100
    ante = params.get("ante") if params.get("ante") in ANTES else "bb"  # 기본은 BB 앤티
    sb = min(number(params.get("sb", ""), 0.5, 0.1), 1.0)  # SB 크기(BB). BB보다 클 수 없다
    early = number(params.get("early", ""), 0.0, 0.0)
    # 브랜드 → 게임 → 레벨을 고르면 시작 스택(첫 엔트리 칩 ÷ BB)·얼리칩·앤티를 그 구조에서 정한다.
    brand = params.get("brand") if params.get("brand") in BRANDS else ""
    game = params.get("game") if brand and params.get("game") in BRANDS[brand]["games"] else ""
    level, pay, entries = None, (), 0
    if game:
        info = BRANDS[brand]["games"][game]
        levels = BRANDS[brand]["blinds"][info["blinds"]]["levels"]
        level = int(params["level"]) if params.get("level") in [str(n) for n in range(1, len(levels) + 1)] else 1
        sb_chips, bb, ante_chips = levels[level - 1]
        sb = round(sb_chips / bb, 2)
        start = round(info["chips"][0] / bb, 1)
        early = round(info["early"] / bb, 1)
        ante = "bb" if ante_chips else "none"
        entries = int(number(params.get("entries", ""), max(size, info.get("start_players", size)), size))  # 총 엔트리 수
        pay = tuple(game_payouts(info, entries))
    # 매장 게임을 고르지 않았으면 상금을 직접 받을 수 있다(payouts=1등,2등,…). field는 다른 테이블 스택, icm_w는 ICM 비중
    if not pay and params.get("payouts"):
        pay = tuple(x for x in (number(v, None, 0.0) for v in params["payouts"].split(",")) if x)
    field = tuple(x for x in (number(v, None, 0.1) for v in params.get("field", "").split(",") if v) if x)
    weight = number(params.get("icm_w", ""), 1.0, 0.0)
    weight = min(weight, 1.0)
    method = params.get("sizing") if params.get("sizing") in SIZINGS else "auto"
    custom = {k: number(params.get(f"c_{k}", ""), v, 1.0) for k, v in CUSTOM_DEFAULTS.items()}
    # 자동 오픈 크기: 매장 게임이 open_bb를 정했으면 그 값(캐시게임처럼 3BB 등), 아니면 OPEN_BB
    auto_open = float(BRANDS[brand]["games"][game].get("open_bb", OPEN_BB)) if game else OPEN_BB
    sizing = (method, custom["open"] if method == "custom" else auto_open, custom["three"], custom["four"])
    holds = {}
    for item in qs.get("hold", []):
        name, _, hands = item.partition(":")
        # 클래스('AKs')나 무늬까지 정한 콤보('AhKh'). 콤보는 '이 무늬들 중 하나'라는 뜻이다.
        if picked := [h for h in hands.split(",") if h in GRID_HANDS or is_combo(h)]:
            holds[name] = picked
    late = set(qs.get("late", []))
    buyin = params.get("buyin") if params.get("buyin") in BUY_INS else "freezeout"
    counts = BUY_INS[buyin][1]
    if buyin == "reentry":
        times = int(number(params.get("times", ""), 2, 0))
    else:
        times = int(params["times"]) if params.get("times") in [str(n) for n in counts] else (counts[0] if counts else 0)
    stacks = {}
    for item in qs.get("stack", []):
        name, _, value = item.partition(":")
        if (bb := number(value, None, 1.0)) is not None:
            stacks[name] = bb
    crowd = parse_read(params["crowd"]) if params.get("crowd") in [*GROUPS, "BASELINE"] else DEFAULT_READ
    reads = {}
    for item in qs.get("lock", []):
        name, _, rest = item.partition(":")
        if read := parse_read(rest):
            reads[name] = read

    seats = []
    for index in range(size):
        name = position(index, size)
        begin = start + (0 if name in late else early)  # 이 자리의 시작 스택(얼리칩 포함)
        seats.append(Seat(name, range_key(index, size), index, stacks.get(name, begin), reads.get(name, crowd)))

    def effective(t: Table, actor: Seat) -> float:
        """판을 시작할 때(앤티 전) 내 스택과 상대 스택 가운데 작은 쪽.

        레이즈를 받을 때는 팟에 들어온 상대(폴드하지 않은 레이저·콜러) 가운데 가장 큰 스택과 비교한다.
        15BB 오프너를 50BB가 받으면 유효 스택은 15다(뒤에 남은 깊은 스택은 비교하지 않는다).
        아직 레이즈가 없으면(오픈·림프) 폴드하지 않은 모든 상대 가운데 가장 큰 스택과 비교한다.
        """
        if t.raisers and t.raisers[-1] != actor.name:
            involved = set(t.raisers) | set(t.callers or [])
            others = [s.stack for s in seats if s is not actor and s.name not in t.folded and s.name in involved]
        else:
            others = [s.stack for s in seats if s is not actor and s.name not in t.folded]
        return min(actor.stack, max(others, default=actor.stack))

    def depth_of(t: Table, actor: Seat) -> str:
        return stack_depth(BASELINE, effective(t, actor))

    table = deal(seats, ante, sizing, pay, field, weight, sb)
    ante_total = dead_money(table)
    line = [x for x in params.get("line", "").split(",") if x]
    history, actor, end = play(table, line, depth_of)
    result = {
        "grid": GRID,
        "sizes": [{"name": n, "label": "헤즈업" if n == 2 else f"{n}인"} for n in TABLE_SIZES],
        "starts": START_STACKS,
        "antes": [{"name": k, "label": v[0]} for k, v in ANTES.items()],
        "ante": ante, "sb": sb, "early": early, "sizing": method, "custom": custom, "auto_open": auto_open,
        "sizings": [{"name": k, "label": v} for k, v in SIZINGS.items()],
        "holds": {n: h for n, h in holds.items() if n in {s.name for s in seats}},
        "buyins": [{"name": k, "label": v[0]} for k, v in BUY_INS.items()], "buyin": buyin, "times": times,
        "times_choices": [{"value": n, "label": f"{n}회" if n else "무제한"} for n in counts],
        "bases": [{"name": s.name, "label": s.label} for s in BASE_STYLES],
        "traits": [{"name": t.name, "label": t.label} for t in TRAITS],
        "groups": [{"name": k, "label": v[0]} for k, v in GROUPS.items()] + [{"name": "BASELINE", "label": "기준(균형)"}],
        "crowd": crowd.name,
        "size": size, "start": start, "brand": brand, "game": game, "level": level, "brands": brand_list(),
        # ICM: 총 엔트리, 등수별 상금(바인권 매수), 판을 시작할 때 스택으로 본 자리별 상금 기댓값
        "icm": {"entries": entries, "payouts": list(pay), "left": len(seats) + len(field), "weight": weight,
                "shares": dict(zip([s.name for s in seats], (round(v, 2) for v in icm([s.stack for s in seats] + list(field), list(pay)))))}
        if pay else None,
        "line": [h["token"] for h in history], "history": history, "end": end, "pot": table.pot,
        "actor": actor.name if actor else None,
        "seats": [{"name": s.name, "seat": s.index + 1, "stack": s.stack, "left": round(table.total[s.name] - table.bets[s.name], 1),  # left: 뒤에 남은 칩
                   "early": bool(early) and s.name not in late,
                   "read": s.read.name, "label": s.read.label, "bet": table.bets[s.name],
                   "folded": s.name in table.folded, "allin": table.bets[s.name] >= table.total[s.name],
                   "button": s.key in ("BTN", "BTN/SB")} for s in seats],
    }
    slots = parse_board(params.get("board", ""))
    result.update({"board": slots, "texture": texture(slots), "categories": CATEGORIES})
    if actor is None:
        alive = [s for s in sorted(seats, key=lambda s: s.index) if s.name not in table.folded]  # 포스트플랍 순서
        if len(alive) >= 2:
            result.update(postflop_view(params, seats, ante, result, table, alive, slots, holds, depth_of, sizing))
        return result

    depth = depth_of(table, actor)
    ante_f = ante_factor(ante_total) if len(table.raisers) <= 1 else 1.0  # 3벳 이상 팟은 이미 커서 앤티 영향이 작다
    strategy, bluff, evs, notes, details, spot = strategy_for(table, actor, depth, ante_f)
    if ante_total and ante_f != 1.0:
        details.append(f"앤티·SB로 처음 팟이 {1.5 + ante_total:g}BB → 오픈·디펜스 ×{ante_f:.2f}")
    acts = options(table, actor, depth)
    raise_option = next((o for o in acts if o["token"] == "r"), None) or next((o for o in acts if o["token"] == "a"), None)

    def share(part, hands=None):  # 전체 1326콤보 가운데 그 액션의 비율(%)
        return sum(combos(h) * f[part] for h, f in strategy.items() if hands is None or (h in bluff) == hands)
    value_combos, bluff_combos = share(0, False), share(0, True)
    # 레인지 유형: 이 자리가 지금 들고 있는 레인지를 차트의 핸드 강도 순서(ORDER)로 세운다.
    # (상대 레인지 대비 에퀴티로 세우면 A5s 같은 블러프가 스몰 페어·수딧 커넥터보다 위에 와 보통 쓰는 분류와 어긋난다)
    own = line_ranges(seats, ante, result["line"], depth_of, sizing, pay, field, weight, sb)[actor.name]  # 핸드 → 비중(이 줄에서 남은 레인지)
    whole = {h: combos(h) * w for h, w in own.items()}
    strength = {h: -i for i, h in enumerate(ORDER)}
    bluff_share = round(100 * bluff_combos / (value_combos + bluff_combos)) if bluff_combos else 0
    shape = shape_text(strategy, whole, strength, raise_option["label"].split(" ")[0] if raise_option else "레이즈",
                       next(o["label"] for o in acts if o["token"] == "c").split(" ")[0], bluff_share)
    if shape:
        details.append("레인지 유형: 폴드하지 않는 레인지를 차트의 핸드 강도 순서로 세워 본 모양"
                       "(리니어·머지드·폴러라이즈드·컨덴스드, 캡드 = 넛츠급이 거의 없음)")
    result.update({
        "depth": depth, "effective": effective(table, actor),
        "depth_label": f"셔브 {BASELINE.push_bb + 1}~{SHOVE_BB}BB" if shove_band(table, actor, depth) else depth_label(BASELINE, depth),
        "spot": spot, "options": acts,
        "raise_label": raise_option["label"] if raise_option else "",
        "raise_jam": bool(raise_option) and raise_option["token"] == "a",  # 차트의 레이즈가 올인(셔브)이다
        "call_label": next(o["label"] for o in acts if o["token"] == "c"),
        "strategy": {h: {"raise": round(f[0], 2), "call": round(f[1], 2), "bluff": h in bluff}
                     | ({"jam": f[2]} if len(f) > 2 else {})  # jam: 공격 중 올인 비율(셔브 구간의 오픈)
                     for h, f in strategy.items() if f[0] or f[1]},
        "ev": {h: round(ev, 2) for h, ev in evs.items()},  # 블러프 후보(밸류·콜이 아닌 핸드)의 레이즈 EV(BB)
        "raise_pct": round(share(0) / 13.26), "call_pct": round(share(1) / 13.26),
        "shape": shape, "bluff_share": bluff_share,
        "actor_range": {h: round(w, 3) for h, w in own.items() if w > 0.001},  # 차례인 자리가 지금 들고 있을 레인지
        "notes": notes, "details": details,
    })
    return result


def class_view(rng: dict[str, float]) -> dict[str, float]:
    """콤보 키('AhKh')를 클래스 비중으로 바꾼다. 콤보 하나는 그 클래스 콤보 수 가운데 하나만큼이다."""
    result: dict[str, float] = {}
    for h, w in rng.items():
        key = combo_class(h) if is_combo(h) else h
        result[key] = min(1.0, result.get(key, 0.0) + (w / combos(key) if is_combo(h) else w))
    return result


def suited(slots: list[str], dead: set[str] = frozenset()) -> list[str]:
    """'J?'처럼 무늬를 모르는 칸을 보드에 아직 없는 무늬부터 채운다(레인보우에 가깝게, 같은 카드와 dead 카드는 피한다)."""
    taken = {x for x in slots if "?" not in x} | set(dead)
    result = []
    for slot in slots:
        if "?" in slot:
            used = {c[1] for c in result} | {x[1] for x in slots if "?" not in x}
            order = [x for x in "shdc" if x not in used] + list("shdc")
            slot = next(slot[0] + x for x in order if slot[0] + x not in taken)
            taken.add(slot)
        result.append(slot)
    return result


def brand_list() -> list[dict]:
    """페이지에 줄 브랜드 → 게임 목록: 게임마다 바이인, 칩, 레벨(SB/BB/앤티), 상금 문구. 구조를 아직 넣지 않은 게임(planned_games)은 '예정'으로만 붙인다."""
    return ([{"name": key, "label": b["name"], "games": game_list(b)} for key, b in BRANDS.items()]
            + [{"name": "", "label": f"{name} (예정)", "games": [], "planned": True} for name in PLANNED_BRANDS])


def game_list(brand: dict) -> list[dict]:
    result = []
    for key, g in brand["games"].items():
        blinds = brand["blinds"][g["blinds"]]
        result.append({
            "name": key, "label": g["name"], "won": g["tickets"] * brand["ticket_won"], "tickets": g["tickets"],
            "chips": g["chips"], "early": g["early"], "minutes": g.get("minutes"),
            "start_players": g.get("start_players"), "last_entry_level": g.get("last_entry_level"), "prize": g["prize"],
            "notes": g.get("notes", []),
            # 레벨마다 시간이 다르면 구조표의 minutes(레벨별 분)를 쓴다
            "levels": [{"level": i + 1, "sb": sb, "bb": bb, "ante": ante, "break": i + 1 in blinds["breaks"],
                        "minutes": blinds["minutes"][i] if "minutes" in blinds else g["minutes"]}
                       for i, (sb, bb, ante) in enumerate(blinds["levels"])],
        })
    return result + [{"name": "", "label": f"{name} (예정)", "planned": True} for name in brand.get("planned_games", [])]


def postflop_width(seat: Seat, depth: str) -> float:
    """포스트플랍에서 계속하는 폭의 읽음 배율: 프리플랍 디펜스(BB가 CO 오픈을 받을 때) 폭으로 가늠한다(가정)."""
    sub = vs_open_key("CO", "BB")
    depth = "short" if depth == PUSH else depth  # 푸시폴드 구간엔 디펜스 표 배율이 없어 가장 얕은 표 구간으로 본다
    return clamp(ratio(seat.read, [("vs_open.raise", sub), ("vs_open.call", sub)], depth))


BLUFF_LEAN = (0.2, 3.0)  # 포스트플랍 블러프 배율(성향 bluff ÷ 기준 bluff)의 범위
STRENGTH_LEAN = 0.25  # 콜 최소 족보 등급(call_strength)이 기준보다 한 등급 높을 때마다 콜다운에서 빼는 값(가정)


def postflop_lean(seat: Seat) -> tuple[float, float, float]:
    """포스트플랍 성향 (블러프 배율, 콜다운, 밸류 기준): 읽음의 소속 성향을 빈도로 가중 평균해 기준(TAG)과 비교한다(봇 성향 값).
    블러프 배율 = bluff ÷ 기준, 콜다운 = call_down 차이 − STRENGTH_LEAN × call_strength 차이, 밸류 기준 = bet_strength 차이.
    레크는 블러프가 적고(밸류 위주) 약한 패로 따라가며, 레귤러는 블러프가 더 섞이고 잘 접는다."""
    if seat.read == DEFAULT_READ:
        return NO_LEAN
    total = sum(w for _, w in seat.read.members)
    avg = lambda f: sum(f(s) * w for s, w in seat.read.members) / total
    factor = min(BLUFF_LEAN[1], max(BLUFF_LEAN[0], avg(lambda s: s.bluff) / BASELINE.bluff))
    sticky = avg(lambda s: s.call_down - BASELINE.call_down - STRENGTH_LEAN * (s.call_strength - BASELINE.call_strength))
    strict = avg(lambda s: s.bet_strength - BASELINE.bet_strength)
    return (round(factor, 2), round(max(-0.9, sticky), 2), round(strict, 2))


MAX_PRESSURE = 4.0  # ICM 리스크 프리미엄의 상한(남은 칩이 아주 작을 때 비율이 튀지 않게)


def icm_pressure(t: Table):
    """포스트플랍 ICM 리스크 프리미엄 함수 bubble(p, me, opp).

    me와 opp가 남은 칩(작은 쪽)을 걸고 지금 팟을 다툰다고 보고, 폴드했을 때보다 이겨서 얻는 칩 하나의 상금 가치와
    져서 잃는 칩 하나의 상금 가치를 비교한다(잃는 쪽 ÷ 얻는 쪽). 칩 EV면 1, 버블에서는 1보다 크다.
    폴드한 자리의 스택과 다른 테이블 스택(t.field)도 ICM에 넣는다. 리엔트리 비중(t.icm_weight)은 worth가 섞는다.
    """
    rest = {s.name: t.total[s.name] - t.bets[s.name] for s in t.seats}  # 프리플랍이 끝난 뒤 남은 칩(폴드한 자리 포함)
    memo = {}

    def bubble(p, me: str, opp: str) -> float:
        x = min(p.left[me], p.left[opp])
        if x <= 0:
            return 1.0
        base = rest | p.left
        key = (me, opp, round(p.pot, 1), tuple(round(base[s.name], 1) for s in t.seats))
        if key not in memo:
            def value(changes):
                st = base | changes
                return worth(t, [st[s.name] for s in t.seats], me, False)
            fold = value({opp: base[opp] + p.pot})
            win = value({me: base[me] + p.pot + x, opp: base[opp] - x})
            lose = value({me: base[me] - x, opp: base[opp] + p.pot + x})
            gain, loss = (win - fold) / (p.pot + x), (fold - lose) / x
            memo[key] = min(MAX_PRESSURE, max(1.0, loss / gain)) if gain > 0 else MAX_PRESSURE
        return memo[key]

    return bubble


_starts: dict = {}


def start_analysis(ranges: dict, slots: list[str], known: dict | None = None) -> dict:
    """스트리트를 시작할 때 레인지끼리의 analyze(). 같은 스트리트의 노드마다 같으니 기억해 둔다(몬테카를로가 느리다).
    known은 같은 입력으로 이미 센 결과(있으면 다시 세지 않는다)."""
    key = (tuple((n, frozen(r)) for n, r in sorted(ranges.items())), tuple(slots))
    if key not in _starts:
        if len(_starts) > 64:
            _starts.clear()
        _starts[key] = known or analyze(ranges, slots)
    return _starts[key]


def postflop_view(params, seats, ante, result, table, alive, slots, holds, depth_of, sizing) -> dict:
    """프리플랍이 끝난 뒤: 포스트플랍 액션을 따라가 남은 레인지, 보드 분석, 차례인 자리의 전략."""
    ranges = line_ranges(seats, ante, result["line"], depth_of, sizing, table.payouts, table.field, table.icm_weight, table.sb)
    names = [s.name for s in alive]
    # 숫자를 아는 카드까지 진행한다. 무늬를 모르는 칸은 레인보우로 채워 계산한다(가정). 정한 콤보의 카드는 피한다.
    exact = next((i for i, x in enumerate(slots) if x[0] == "?"), len(slots))
    dead = {c for h in holds.values() for x in h if is_combo(x) for c in (x[:2], x[2:])}
    board = suited(slots[:exact], dead)
    known = set(board) | {x for x in slots if "?" not in x}
    held = {}
    for n, hands in holds.items():  # 보드와 겹치는 콤보는 뺀다(다 겹치면 모른다고 본다)
        keep = [h for h in hands if not (is_combo(h) and {h[:2], h[2:]} & known)]
        if n in names and keep:
            held[n] = dict.fromkeys(keep, 1.0)
    start = Post(names, {s.name: round(table.total[s.name] - table.bets[s.name], 1) for s in alive}, table.pot)
    widths = {s.name: postflop_width(s, depth_of(table, s)) for s in alive}
    leans = {s.name: postflop_lean(s) for s in alive}
    tokens = [x for x in params.get("post", "").split(",") if x]
    bubble = icm_pressure(table) if table.payouts else None
    p, history, actor, end, public = replay(start, tokens, board, exact, {n: ranges[n] for n in names}, held, widths, bubble, leans)
    exact_ranges = {n: held.get(n) or public[n] for n in p.alive()}  # 계산용(콤보 키 그대로)
    shown = {n: {h: round(w, 3) for h, w in class_view(r).items() if w > 0.001} for n, r in exact_ranges.items()}  # 표 칸(클래스)
    focus = params.get("focus") if params.get("focus") in shown else p.alive()[0]
    street_slots = board[:3 + p.street] if actor else board + slots[exact:]
    for seat in result["seats"]:  # 테이블에는 이번 스트리트에 낸 칩을 보인다
        if history or actor:
            seat["bet"] = p.bets.get(seat["name"], 0.0)
        seat["folded"] = seat["folded"] or seat["name"] in p.folded
        if seat["name"] in p.left:
            seat["allin"] = p.left[seat["name"]] <= 0
            seat["left"] = round(p.left[seat["name"]], 1)
    # 다음 스트리트 카드를 기다리면, 정확히 골라야 하는 보드 칸 번호(트리에서 바로 고르게)
    waiting = actor is None and len(p.alive()) > 1 and "쇼다운" not in end
    need = list(range(0 if p.street == 0 else 2 + p.street, 3 + p.street)) if waiting and exact < 3 + p.street else []  # 그 스트리트 칸 전부
    out = {"post": [h["token"] for h in history], "post_history": history, "pot": p.pot, "need": need,
           "assumed": board if board != slots[:exact] else [],  # 무늬를 모르는 칸을 채운 보드
           "street": STREETS[p.street] if actor else None,
           "end": end if history or exact >= 3 else f"{result['end']} · 플랍 카드를 고르면 포스트플랍 액션을 고를 수 있습니다",
           "ranges": shown, "focus": focus, "leans": leans,  # 자리마다 포스트플랍 성향(블러프 배율, 콜다운, 밸류 기준)
           "analysis": analyze(exact_ranges, street_slots) if len(street_slots) >= 3 else None}
    if not actor:
        return out
    acts = post_options(p, actor)
    results = post_node(p, actor, board, public, held, widths, sizes_of(p, actor), bubble, leans)
    if leans[actor] != NO_LEAN:  # 성향을 읽은 자리는 그 성향대로 친다(블러프 빈도·콜다운)
        facing = p.to_call > p.bets.get(actor, 0.0)
        results = {k: dict(r, strategy=lean(r["strategy"], r["bluff"], facing, leans[actor], r["equity"])) for k, r in results.items()}
    icm_notes = []
    if bubble:  # 해설: 가장 무거운 상대와 맞설 때 잃는 칩이 얻는 칩보다 몇 배 무거운지
        b, who = max((bubble(p, actor, n), n) for n in p.alive() if n != actor)
        if b > 1.05:
                icm_notes.append(f"ICM 리스크 프리미엄 ×{b:.2f} ({who}와 맞설 때 잃는 칩이 얻는 칩보다 {b:.2f}배 무겁다)")
    # 추천 크기: 총 EV가 가장 큰 크기. 어느 크기에서도 벳·레이즈하는 핸드가 없으면 추천하지 않는다.
    # 한 스트리트만 보는 계산은 뒤 스트리트의 가치를 빼먹어 올인을 과대평가하므로, SPR이 JAM_SPR보다 크면 올인은 추천에서 뺀다.
    # 오버벳도 같은 까닭(뒤 스트리트의 가치·임플라이드 오즈를 빼먹어 지금 크게 거는 쪽이 부풀려진다)으로, 벳 레인지가 폴러라이즈드일
    # 때만 추천한다. 머지드·리니어 레인지로 오버벳하는 건 일반적인 라인이 아니다.
    # 팟보다 큰 벳(올인 포함)은 넛 어드밴티지가 있을 때만 추천한다: 한 스트리트 계산은 큰 벳일수록 폴드 에퀴티를 부풀려(상대의
    # 체크레이즈·뒤 스트리트가 없다) 투오버 같은 핸드까지 체크로 밀어낸다. 넛츠급을 더 많이 가진 쪽이 크게 거는 게 일반적인 라인이다
    mine = p.bets.get(actor, 0.0)
    # 레인지·넛 어드밴티지는 이번 스트리트를 시작할 때의 레인지끼리 본다(정한 핸드는 빼고). 이번 스트리트 액션으로 좁힌
    # 레인지는 한 스트리트 계산의 버릇(체크 레인지에서 강한 핸드가 다 빠진다)이 섞여 넛츠급 비율이 왜곡된다
    k = sum(h["street"] != STREETS[p.street] for h in history)
    start_public = replay(start, tokens[:k], board, exact, {n: ranges[n] for n in names}, {}, widths, bubble, leans)[4] if k < len(tokens) else public
    same = k == len(tokens) and not held  # 스트리트 첫 노드에 정한 핸드도 없으면 위 analysis와 같은 계산이다
    out["advantage"] = advantage(start_analysis({n: start_public[n] for n in p.alive()}, street_slots,
                                                out["analysis"] if same else None)["players"], actor)
    nut_side = (out["advantage"] or {}).get("nut")
    big = {o["to"] for o in acts if o["kind"] == "aggr"
           and (o["to"] - p.to_call) / (p.pot + p.to_call - mine) * 100 > OVERBET and nut_side != "me"}
    deep = p.left[actor] > JAM_SPR * p.pot
    own = class_view(held.get(actor) or public[actor])
    weights = {h: combos(h) * own.get(h, 0) for h in own}

    def polar(to):
        r = results[to]
        active = {h: weights.get(h, 0) * sum(f) for h, f in r["strategy"].items()}
        return range_shape({h: weights.get(h, 0) * f[0] for h, f in r["strategy"].items()}, active, r["equity"]) == "폴러라이즈드"

    allowed = {o["to"] for o in acts if o["kind"] == "aggr" and not (deep and o["to"] - mine >= p.left[actor]) and o["to"] not in big
               and not ((o.get("pct") or 0) > OVERBET and o["to"] in results and not polar(o["to"]))}
    attacking = {k: r for k, r in results.items() if k in allowed and any(f[0] for f in r["strategy"].values())}
    recommended = max(attacking or results, key=lambda k: results[k]["total"])
    by_token = {o["token"]: o for o in acts if o["kind"] == "aggr"}
    view = by_token.get(params.get("view", ""), {}).get("to", recommended)
    chosen = results.get(view, results[recommended])
    weights = {h: combos(h) * own.get(h, 0) for h in chosen["strategy"]}
    total = sum(weights.values()) or 1
    aggr_pct = sum(weights[h] * f[0] for h, f in chosen["strategy"].items()) / total
    pass_pct = sum(weights[h] * f[1] for h, f in chosen["strategy"].items()) / total
    bluff_pct = sum(weights[h] * chosen["strategy"][h][0] for h in chosen["bluff"]) / total
    passive = next(o for o in acts if o["kind"] == "passive")
    view_option = next((o for o in acts if o["kind"] == "aggr" and o["to"] == view), None)
    out.update({
        "actor": actor, "end": "", "options": acts,
        "spot": f"{STREETS[p.street]} · 팟 {p.pot:g}BB",
        "raise_label": view_option["label"] if view_option else "", "call_label": passive["label"],
        "raise_jam": bool(view_option) and view_option["token"] == "a",
        "view": view_option["token"] if view_option else None,
        "strategy": {h: {"raise": f[0], "call": f[1], "bluff": h in chosen["bluff"]} for h, f in chosen["strategy"].items()},
        "post_ev": {h: list(v) for h, v in chosen["ev"].items()},
        # 핸드를 정했으면 크기마다 그 핸드의 (공격, 수동) 빈도: 퀴즈가 고른 크기로 벳해도 되는지 채점한다
        "size_strategy": {o["token"]: results[o["to"]]["strategy"] for o in acts if o["kind"] == "aggr" and o["to"] in results}
                         if held.get(actor) else {},
        "bet_sizes": [{"token": o["token"], "label": o["label"] + ("" if o["to"] in allowed else " (넛 어드밴티지 없음, 추천 제외)"
                                                               if o["to"] in big else " (오버벳: 폴러라이즈드 아님, 추천 제외)"
                                                               if (o.get("pct") or 0) > OVERBET else " (SPR>3, 추천 제외)"),
                       "ev": round(results[o["to"]]["total"], 2),
                   "best": o["to"] == recommended and bool(attacking)} for o in acts if o["kind"] == "aggr" and o["to"] in results],
        "raise_pct": round(100 * aggr_pct), "call_pct": round(100 * pass_pct),
        "bluff_share": round(100 * bluff_pct / aggr_pct) if aggr_pct else 0,
        "shape": shape_text(chosen["strategy"], weights, chosen["equity"],
                            view_option["label"].split(" ")[0] if view_option else "벳", passive["label"].split(" ")[0],
                            round(100 * bluff_pct / aggr_pct) if aggr_pct else 0),
        "notes": icm_notes, "details": [],
    })
    return out
