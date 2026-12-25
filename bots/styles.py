"""성향별 규칙 기반 봇. 기본 성향은 BASE_STYLES, 덧붙는 습관은 TRAITS에 있다.

프리플랍은 상황(오픈, 림퍼, 오픈·3벳·4벳 대응, 스퀴즈, 숏스택)별 핸드 레인지로 판단한다.
레인지는 bots/ranges.toml의 기준 레인지를 성향 배율과 유효스택 구간 배율로 넓히거나 좁힌 것이다.
포스트플랍은 완성된 족보 등급과 드로우 아웃 수에, 받은 액션(C벳, 동크, 레이즈)별 대응을 더해 판단한다.
"""

import json
import random
from collections import Counter
from dataclasses import dataclass, replace
from functools import cache
from pathlib import Path

from pokerkit import (AntePosting, BlindOrStraddlePosting, BoardDealing, Card, CheckingOrCalling, CompletionBettingOrRaisingTo,
                      Folding, HoleCardsShowingOrMucking, Label, StandardHighHand, State)

from bots.blind_equity import combos_of
from bots.ranges import RANGES, chen, hand_class, parse, scale, vs_3bet_key
from simulations.hand import CHIP_UNIT, CHIPS, chip_unit
from simulations.human import dead_small_blind

LABEL_ORDER = list(Label)  # HIGH_CARD(0) ... STRAIGHT_FLUSH(8)
RANK_ORDER = "23456789TJQKA"
# 오픈 레인지 키(11인 자리 이름). 버튼까지 남은 거리로 고른다(0=버튼). 9인 UTG는 11인 UTG+2와 같다.
SEATS_FROM_BUTTON = ["BTN", "CO", "HJ", "LJ", "UTG+4", "UTG+3", "UTG+2", "UTG+1", "UTG"]
# 오픈한 자리 묶음(ranges.toml의 vs_open 키). BB의 레이즈는 림퍼 상대 아이솔레이션뿐이라 중반 오픈처럼 본다.
OPENER_GROUP = {"UTG": "EP", "UTG+1": "EP", "UTG+2": "EP", "UTG+3": "EP", "UTG+4": "EP", "LJ": "MP", "HJ": "MP", "CO": "CO", "BTN": "BTN",
                "SB": "SB", "BTN/SB": "SB", "BB": "MP"}
SQUEEZE_PER_CALLER = 0.85  # 스퀴즈할 때 콜러가 한 명 늘 때마다 레인지를 이만큼 좁힌다(가정값)
# 블라인드 디펜스(가정값): 팟오즈로 받는다. 오픈한 자리의 오픈 레인지를 상대로 한 에쿼티(blind_equity.json)에
# 실현율을 곱한 값이 콜 가격(콜 금액 ÷ 콜한 뒤 팟)보다 크면 콜한다. 그래서 민레이즈·BB 앤티·동전 블라인드·앞의 콜러가
# 저절로 반영된다. 실현율은 포지션 없이 칠 때의 대략값이다: 핸드 종류(페어·수딧 > 오프수트 A·K·브로드웨이·커넥터 >
# 나머지 오프수트)에 에쿼티 비례(에쿼티 ÷ 50%)를 곱한다. 약한 핸드일수록 플랍 이후 끝까지 가기 어렵기 때문이다.
# 값은 앤티 경기의 봇 오픈(2.2BB, ANTE_OPEN_BB)에서 TAG의 BB 방어가 대략 UTG 오픈 41%, CO 72%, BTN 81%가 되게 맞췄다
# (같은 앤티에서 UTG 2BB 오픈에는 51%, 2.5BB 오픈에는 30%. 앤티 없는 헤즈업 버튼 2BB 오픈에는 70%, 2.5BB에는 60%).
# 예전 값 (0.9, 0.8, 0.7)은 2BB 오픈에 맞춘 것이라 2.5BB 앤티 오픈에 UTG 22%만 지켜 앞 포지션 오픈에 과폴드했다.
# SB는 BB가 뒤에 남아 있어 더 깎고, 콜러가 있으면 한 명마다 더 깎는다. 성향은 요구 기준만 바꾼다:
# 콜 배율이 낮을수록 더 높은 실현 에쿼티를 요구하되(타이트한 성향도 BLIND_CALL_FLOOR보다는 덜 좁히지 않는다),
# 버블에서 사리는 성향은 버블 배율만큼 더 요구한다. 성향의 기존 콜 레인지(습관 포함)는 그대로 더한다.
BLIND_EQUITY = json.loads(Path(__file__).with_name("blind_equity.json").read_text())
BLIND_REALIZE = (1.05, 0.95, 0.85)
BLIND_SB_REALIZE = 0.85
BLIND_CALLER_REALIZE = 0.9
BLIND_CALL_FLOOR = 0.7
# 짧은 올인 받기(가정값): 푸시폴드 구간에서 한 명이 올인하고 아직 콜러가 없으면, 푸시 레인지 상대 에쿼티
# (blind_equity.json의 push, SB가 올인했으면 push_sb)가 콜 가격 이상이면 콜한다. 올인이라 실현율은 1이다.
# 푸시 배율이 낮은 성향일수록 더 높은 에쿼티를 요구한다. 올인한 사람을 SHOVE_COVER배 이상 덮으면 탈락시키려고
# 가격보다 SHOVE_BUST_EDGE만큼 모자란 핸드도 콜하고(라이브의 "잘라내기"), 버블에서도 사리지 않는다.
SHOVE_COVER = 3
SHOVE_BUST_EDGE = 0.04
# 숙련된 성향(savvy > 0)이 섞는 레귤러의 플레이(가정값). 확률은 savvy를 곱해서 쓴다.
# 프리플랍
POLAR_3BET = 0.4  # 뒷자리 오픈에 [polar] 블러프 핸드로 3벳할 확률. 콜러가 한 명이면(SB·BB의 스퀴즈 등) 같은 확률로 스퀴즈한다
RESHOVE_BB = 25  # 유효스택이 이 BB 이하면 3벳 대신 올인한다([reshove] 레인지를 더한다)
OVERCALL_DEPTH = 15  # 3벳에 콜러가 있을 때 남은 유효스택이 콜 금액의 이 배수 이상이면 [overcall] 핸드로 따라간다
IMPLIED_BEHIND = 3  # 블라인드가 아닌 자리에서 오픈을 받았을 때 뒤에 남은 사람이 이하이고(CO·BTN) 스택이 OVERCALL_DEPTH배 이상이면
# 같은 [overcall] 핸드(셋을 노리는 페어, 수딧 A·커넥터)로 임플라이드 오즈 콜을 한다
LIMP_SHOVE_BB = 15  # 유효스택이 이 BB 이하이고 앞이 모두 폴드했으면 프리미엄으로 가끔 림프했다가 레이즈가 오면 올인한다
LIMP_TRAP = 0.3
LIMP_JAM_BB, SB_LIMP_JAM = 20, 0.5  # SB 림프 셔브(ranges.toml의 limp_shove): 이 BB 이하에서 이 확률(× savvy)로 림프했다가 올인한다
LIMP_JAM = frozenset(parse(RANGES["limp_shove"]["sb"]))
PREMIUMS = frozenset(parse("QQ+, AKs, AKo"))
BUBBLE_BIG = 1.3  # 버블에서 테이블 2위보다 이 배수 이상 많으면 칩리더로 압박한다
BUBBLE_PRESSURE = 0.5  # 칩리더의 오픈·3벳 배율에 더하는 비율
BUBBLE_CAUTION = 0.3  # 나를 덮는 사람의 레이즈를 받은 버블의 미들 스택이 콜 배율에서 빼는 비율
# 포스트플랍
MULTIWAY_BLUFF = 0.5  # 상대가 한 명 늘 때마다 블러프·세미블러프 확률에 곱한다
SEMI_RAISE = 0.5  # 벳을 받았을 때 드로우(아웃 8개 이상)로 레이즈할 확률(semi_bluff에 곱한다). 체크 뒤면 체크레이즈다
GUTSHOT_SEMI = 0.5  # 체크로 넘어왔을 때 거트샷(아웃 4~7개)으로 베팅할 확률(semi_bluff에 곱한다)
BARREL = 0.5  # 플랍에 베팅했고 턴에 겁나는 카드(오버카드, 플러시 가능)가 오면 에어로 다시 베팅할 확률
MISSED_DRAW_BLUFF = 0.4  # 턴까지 드로우로 베팅했는데 리버에서 놓쳤으면 블러프할 확률
# 턴 체크레이즈 → 리버 팟 벳(가정값): 숙련된 성향은 헤즈업 턴에서 체크한 뒤 벳을 받으면 거트샷(아웃 4~7개)으로도
# XR_BLUFF(× semi_bluff) 확률로 체크레이즈한다(아웃 8개 이상은 SEMI_RAISE). 턴 체크레이즈가 콜을 받으면 리버에서 먼저
# 팟 크기로 폴러라이즈드하게 건다: 투페어 이상은 늘, 놓친 드로우(에어)는 XR_BARREL(× savvy) 확률로. 원페어는 체크한다
XR_BLUFF = 0.5
XR_BARREL, XR_RIVER_BET = 0.7, 1.0
DRY_TRAP = 0.3  # 헤즈업 마른 플랍(레인보우, 안 이어짐)에서 탑페어로 체크할 확률
SET_TRAP = 0.4  # 같은 플랍에서 트립스 이상으로 체크(체크레이즈·턴 노림)할 확률
DRY_BET, WET_BET = 1 / 3, 3 / 4  # 플랍 베팅 크기(팟 대비): 마른 보드와 페어 보드는 작게, 젖은 보드는 크게
# 레인지·넛 어드밴티지(가정값): 헤즈업 싱글 레이즈 팟의 플랍에서 숙련된 레이저는 ranges.toml의 기준 레인지(레이저 자리의
# open, 콜한 자리의 vs_open call)로 보드를 읽는다. 레인지 어드밴티지는 탑페어 이상(오버페어 포함) 콤보 비율의 차,
# 넛 어드밴티지는 투페어 이상 콤보 비율의 차다. 레인지가 RANGE_EDGE 이상 앞서면 C벳 블러프를 늘리고,
# 콜러가 넛에서 NUT_EDGE 이상 앞서면 블러프를 줄이고 젖은 보드라도 작게 친다(예: UTG 오픈 대 BB 콜의 654).
RANGE_EDGE, NUT_EDGE = 0.1, 0.02
RANGE_CBET = 0.5  # 위 두 경우에 C벳 블러프 확률을 (1 ± 이만큼 × savvy)배 한다
OVERBET, OVERBET_CHANCE = 1.25, 0.3  # 리버에서 트립스 이상이나 블러프로 오버벳할 크기와 확률
# 숙련된 성향의 MDF 방어(봇끼리 헤즈업에서 플랍 벳에 60%, 레이즈에 82%를 접고 리버 벳에는 19%만 접었다)
FLOAT = 0.9  # 플랍에서 팟 절반 이하 벳을 받았을 때 A 하이·오버카드 둘·백도어 플러시 드로우로 콜(플로트)할 확률
# 상대 관찰(1단계): 숙련된 성향은 같은 테이블의 판을 보며 상대별로 포스트플랍 벳을 받았을 때 접은 비율을 센다.
# 사전값을 섞은 비율((폴드 + READ_PRIOR × READ_WEIGHT) / (받은 벳 + READ_WEIGHT))이 기준을 넘으면 태그하고 헤즈업에서 노린다.
# 현실의 레귤러보다 조금 빨리(받은 벳 READ_MIN번부터) 알아채게 했다. 노리는 세기는 savvy에 비례한다(피쉬·초보는 노리지 않는다).
READ_PRIOR, READ_WEIGHT, READ_MIN = 0.45, 10, 12
TAG_OVERFOLD, TAG_STATION = "과폴드", "콜링 스테이션"
OVERFOLD_AT, STATION_AT = 0.6, 0.25  # 이 폴드율 이상이면 과폴드, 이하면 콜링 스테이션
OVERFOLD_BLUFF = 0.6  # 과폴드에게는 에어로도 이 확률(× savvy)까지 벳한다(모든 스트리트)
STATION_BLUFF_CUT = 0.9  # 콜링 스테이션에게는 이 확률(× savvy)로 블러프·세미블러프를 접고, 약한 페어도 턴·리버에 밸류 벳한다
# 상대 관찰 2단계: 프리플랍 참여율, 체크레이즈, 쇼다운에 공개된 리버 벳. 한 상대를 보는 판은 40~50판쯤이라
# 공개된 리버 벳·체크레이즈 기회는 몇 번뿐이다. 실제 레귤러처럼 한두 번의 쇼다운으로 읽되 조금 더 빠르게 잡았다.
TAG_TIGHT, TAG_CHECK_RAISER, TAG_BLUFFER, TAG_HONEST, TAG_POLAR = "타이트", "체크레이즈 많음", "블러퍼", "정직", "폴라 사이즈"
TIGHT_HANDS, TIGHT_VPIP = 25, 0.15  # 이만큼 본 판에서 VPIP가 이하면 타이트
STEAL_WIDEN = 0.5  # 뒤에 남은 사람이 모두 타이트하면 오픈 레인지를 (1 + 이만큼 × savvy)배로 넓힌다
TIGHT_RESPECT = 0.4  # 타이트한 사람의 3벳에는 계속 가는 레인지를 이만큼(× savvy) 좁힌다
CHECK_RAISES, CHECK_RAISE_AT = 2, 0.25  # 체크레이즈를 이만큼 이상, 체크한 뒤 벳을 받은 기회의 이 비율 이상 했으면 체크레이즈 많음
TRAP_RESPECT = 0.5  # 체크레이즈 많은 상대에게는 블러프를 이만큼(× savvy) 줄이고, 그의 레이즈에 탑페어로 버티지 않는다
BLUFFER_SHOWN, BLUFFER_AT = 2, 0.5  # 쇼다운에 공개된 리버 벳이 이만큼 이상이고 에어(hand_strength 0)가 이 비율 이상이면 블러퍼(페어로 받는다)
HONEST_SHOWN = 3  # 공개된 리버 벳이 이만큼 이상인데 에어가 한 번도 없으면 정직(큰 리버 벳에 탑페어도 접는다)
POLAR_SHOWN = 2  # 공개된 리버 오버벳이 이만큼 이상이고 에어와 투페어 이상이 각각 있으면 폴라 사이즈(오버벳을 페어로 받는다)
# 3벳 크기(가정값). 표준 3벳은 봇이 치는 크기(오픈 × (3 + 오픈과 3벳 사이 콜러 수))다. 숙련된 성향은 표준보다 큰 3벳을 받으면
# 콜 가격이 비싸서 콜 레인지를 (표준 ÷ 실제)배로 좁힌다. 상대별로 표준의 BIG_3BET배 이상인 큰 3벳을 따로 관찰한다:
# 오프너로 큰 3벳을 받았을 때 접은 비율(BIG_3BET_SEEN번부터), 공개된 큰 3벳 핸드가 밸류(THREE_BET_VALUE)였는지,
# 3벳한 뒤 4벳을 받았을 때 접은 비율. 큰 3벳에 자주 접는 상대에게는 모든 3벳을, 큰 3벳에도 따라오는 상대에게는 밸류 3벳만
# BIG_3BET_SIZE배로 친다. 큰 3벳이 늘 밸류였던 상대의 큰 3벳에는 콜을 VALUE_RESPECT(× savvy)만큼 더 좁히고, 큰 3벳으로
# 블러프를 보여준 상대에게는 가격으로 좁히지 않는다. 오프너는 3벳한 사람이 4벳에 접을 확률로 FOUR_BET_BLUFF 핸드의
# 4벳 블러프 기대값(폴드 확률 × 팟 - 콜·5벳 확률 × 더 넣는 칩, 콜당했을 때의 에쿼티는 셈하지 않는다)이 0보다 크면 4벳한다.
BIG_3BET = 1.2
BIG_3BET_SIZE = 4.5
BIG_3BET_SEEN, BIG_FOLD_AT, BIG_CALL_AT = 3, 0.7, 0.4  # 큰 3벳에 이 비율 이상 접으면 과폴드, 이하면 따라온다
THREE_BET_VALUE = parse("TT+, AQs+, AQo+")
VALUE_SHOWN = 2  # 공개된 큰 3벳이 이만큼 이상이고 모두 밸류면 '큰 3벳은 밸류'
VALUE_RESPECT = 0.4
FOUR_BET_BLUFF = parse("A5s, QJs")
FOUR_BET_SEEN, FOUR_BET_PRIOR, FOUR_BET_WEIGHT = 2, 0.5, 3  # 4벳 폴드율 = (폴드 + 사전값 × 무게) / (받은 4벳 + 무게)
TAG_FOLD_BIG_3BET, TAG_CALL_BIG_3BET = "큰 3벳에 폴드", "큰 3벳에 콜"
TAG_BIG_3BET_VALUE, TAG_BIG_3BET_BLUFF = "큰 3벳은 밸류", "큰 3벳에 블러프"
SB_FLAT_TO_3BET = 0.3  # SB에서 앞에 콜러 없이 오픈을 받으면 3벳 아니면 폴드: 콜하던 핸드 중 강한 이만큼(콤보)을 3벳으로 올린다
# 턴·리버에서 팟의 이만큼 이상 벳을 받으면 약한 페어는 접는다(봇의 턴·리버 벳은 밸류 위주다). 턴에서는 call_down 확률로 버틴다.
# 2/3 팟 벳이 칩 단위로 반올림돼 조금 작아져도 큰 벳으로 본다
WEAK_FOLD_BET = 0.6


def blind_realization(hand: str, equity: float) -> float:
    """포지션 없이 실현하는 에쿼티 비율(BLIND_REALIZE 설명)."""
    high, low = RANK_ORDER.index(hand[0]), RANK_ORDER.index(hand[1])
    if len(hand) == 2 or hand[2] == "s":
        kind = BLIND_REALIZE[0]
    elif high >= RANK_ORDER.index("K") or low >= RANK_ORDER.index("T") or (high - low <= 2 and low >= RANK_ORDER.index("6")):
        kind = BLIND_REALIZE[1]
    else:
        kind = BLIND_REALIZE[2]
    return kind * equity / 0.5


def dry_flop(board: list[str]) -> bool:
    """플랍 세 장이 모두 무늬가 다르고 스트레이트로 이어지지 않는다(세 끝수가 다섯 칸 안에 들지 않는다)."""
    values = sorted({RANK_ORDER.index(c[0]) for c in board[:3]})
    return len({c[1] for c in board[:3]}) == 3 and not (len(values) == 3 and values[2] - values[0] <= 4)


def float_hand(ranks: list[str], hole: list[str], board: list[str]) -> bool:
    """플랍에서 페어가 없어도 작은 벳에 따라갈 만한 패: A 하이, 보드보다 높은 카드 둘, 백도어 플러시 드로우(내 카드 포함 같은 무늬 셋)."""
    top = max(RANK_ORDER.index(c[0]) for c in board)
    overs = sum(RANK_ORDER.index(r) > top for r in ranks)
    suits = Counter(c[1] for c in hole + board)
    backdoor = any(suits[c[1]] == 3 for c in hole)
    return "A" in ranks or overs == 2 or backdoor


def scare_turn(board: list[str]) -> bool:
    """턴 카드가 플랍보다 높거나, 같은 무늬 세 장을 만들어 플러시가 가능해졌다."""
    turn = board[3]
    over = RANK_ORDER.index(turn[0]) > max(RANK_ORDER.index(c[0]) for c in board[:3])
    flush = sum(c[1] == turn[1] for c in board[:3]) == 2
    return over or flush


def chen_score(cards) -> int:
    """Bill Chen의 프리플랍 핸드 점수(대략 -1 ~ 20, 0.5는 올림)."""
    return chen(hand_class(cards))


def board_strength(board: list[str]) -> int:
    """보드 3~4장만으로 만든 족보 등급. 이때는 스트레이트와 플러시가 나올 수 없다."""
    counts = sorted(Counter(c[0] for c in board).values(), reverse=True)
    if counts[0] == 4:
        return 7
    return {3: 3, 2: 2 if counts[:2] == [2, 2] else 1}.get(counts[0], 0)


KICKER_ONLY = {0, 1, 3, 7}  # 보드와 같은 등급이면 키커 차이뿐인 족보(하이카드, 페어, 트립스, 포카드)


def made_strength(state: State, player: int) -> int:
    """지금 상태에서 player의 hand_strength."""
    return hand_strength([repr(c) for c in state.hole_cards[player]], [repr(c) for c in state.get_board_cards(0)])


def hand_strength(hole: list[str], board: list[str]) -> int:
    """내 카드가 보탠 족보 등급(0=하이카드 ~ 8=스트레이트 플러시).

    보드만으로 만든 족보보다 낫지 않으면 0이다. 보드 5장이 다 깔리면 실제 족보 값으로 비교해서,
    보드 스트레이트 위의 더 높은 스트레이트 같은 같은 등급의 더 좋은 패는 인정하고 키커 차이는 인정하지 않는다.
    투 페어 보드에서는 내 카드가 페어를 이뤄 투 페어가 바뀌었을 때만 인정한다.
    보드 페어 위의 페어·투 페어는 한 등급 내린다.
    """
    hand = StandardHighHand.from_game("".join(hole), "".join(board))
    strength = LABEL_ORDER.index(hand.entry.label)
    board_hand = StandardHighHand("".join(board)) if len(board) == 5 else None
    board_label = LABEL_ORDER.index(board_hand.entry.label) if board_hand else board_strength(board)
    if strength == board_label == 2:
        pairs = {rank for rank, count in Counter(repr(c)[0] for c in hand.cards).items() if count == 2}
        if not pairs & {c[0] for c in hole}:
            return 0
    elif strength == board_label and (board_hand is None or strength in KICKER_ONLY or hand <= board_hand):
        return 0
    board_paired = len({c[0] for c in board}) < len(board)
    if board_paired and strength in (1, 2):
        strength -= 1
    return strength


def draw_outs(state: State, player: int) -> int:
    """플랍·턴에서 내 카드가 들어간 플러시·스트레이트 드로우의 아웃 수(근사). 리버와 이미 완성된 패는 0이다.

    플러시 드로우 9, 양방향 스트레이트 8, 거트샷 4이고, 둘이 겹치면 서로 겹치는 2장을 뺀다.
    """
    board = [repr(c) for c in state.get_board_cards(0)]
    if len(board) not in (3, 4):
        return 0
    if LABEL_ORDER.index(state.get_hand(player, 0, 0).entry.label) >= 4:  # 스트레이트 이상
        return 0
    hole = [repr(c) for c in state.hole_cards[player]]
    cards = hole + board

    flush = any(sum(c[1] == h[1] for c in cards) == 4 for h in hole)

    def values(rank):
        value = RANK_ORDER.index(rank) + 2
        return {value, 1} if value == 14 else {value}  # A는 1로도 쓴다

    every = set().union(*(values(c[0]) for c in cards))
    mine = set().union(*(values(c[0]) for c in hole))
    completions = set()
    for low in range(1, 11):
        window = set(range(low, low + 5))
        missing = window - every
        if len(missing) == 1 and window & mine:
            completions |= missing
    straight = min(4 * len(completions), 8)
    return 9 * flush + straight - (2 if flush and straight else 0)


def preflop_raiser(state: State) -> int | None:
    """프리플랍에서 마지막으로 레이즈한 플레이어."""
    raiser = None
    for operation in state.operations:
        if isinstance(operation, BoardDealing):
            break
        if isinstance(operation, CompletionBettingOrRaisingTo):
            raiser = operation.player_index
    return raiser


def flop_strength(hole: list[str], board: list[str]) -> int:
    """보드가 3장일 때 hand_strength와 같은 값을 pokerkit 없이 구한다(flop_edges가 플랍마다 콤보 천여 개를 센다)."""
    ranks = [c[0] for c in hole + board]
    counts = sorted(map(ranks.count, set(ranks)), reverse=True)
    values = sorted(map(RANK_ORDER.index, set(ranks)))
    flush = len({c[1] for c in hole + board}) == 1
    straight = len(values) == 5 and (values[4] - values[0] == 4 or values == [0, 1, 2, 3, 12])  # A2345 포함
    if straight and flush:
        strength = 8
    elif counts[0] == 4:
        strength = 7
    elif counts[:2] == [3, 2]:
        strength = 6
    elif flush or straight:
        strength = 5 if flush else 4
    else:
        strength = {3: 3, 2: 2 if counts[:2] == [2, 2] else 1}.get(counts[0], 0)
    board_ranks = len({c[0] for c in board})
    if strength == {1: 3, 2: 1}.get(board_ranks, 0):  # 보드 3장만의 족보(트립스·페어·없음)와 같으면 내 카드가 보탠 게 없다
        return 0
    if board_ranks < len(board) and strength in (1, 2):
        strength -= 1
    return strength


@cache
def flop_edges(raiser_pos: str, caller_pos: str, board: tuple[str, ...]) -> tuple[float, float]:
    """레이저 기준 레인지가 콜러 기준 레인지보다 (탑페어 이상, 투페어 이상) 콤보 비율에서 얼마나 앞서는가(RANGE_EDGE 설명)."""
    opener, me = vs_open_key(raiser_pos, caller_pos).split(".")
    top = max(RANK_ORDER.index(c[0]) for c in board)
    shares = []
    for text in (RANGES["open"][raiser_pos], RANGES["vs_open"][opener][me]["call"]):
        total = good = nuts = 0
        for hand in parse(text):
            for hole in combos_of(hand):
                if set(hole) & set(board):
                    continue
                strength = flop_strength(list(hole), list(board))
                values = {RANK_ORDER.index(c[0]) for c in hole}
                top_pair = strength == 1 and (top in values or (len(values) == 1 and min(values) > top))
                total += 1
                good += strength >= 2 or top_pair
                nuts += strength >= 2
        shares.append((good / total, nuts / total))
    (raiser_good, raiser_nuts), (caller_good, caller_nuts) = shares
    return raiser_good - caller_good, raiser_nuts - caller_nuts


TILT_LOSS = 0.3  # 한 판에 판 시작 스택의 이만큼을 잃으면 틸트에 빠진다
TILT_HANDS = 10  # 틸트가 이어지는 판 수
SCARED_POT = 0.5  # 팟이 남은 스택의 이만큼을 넘으면 겁먹는다
SCARED_RAISE = 0.15  # 프리플랍 레이즈가 스택의 이만큼을 넘으면 겁먹는다
CHEAP_CALL = 0.2  # 콜에 필요한 승률이 이 이하면(짧은 올인 등) 콜 기준 이상의 패는 따라간다
# 홈게임 초보의 습관(Style의 loose_raise ~ deep_call)에 쓰는 기준. 조사된 자료가 없어 가정한 값이다.
SHORT_BB = 25  # 스택이 이 BB 이하면 BB에서 레이즈를 받았을 때 너무 사린다(short_fold)
JAM_SHARE = 0.4  # 4벳(3벳의 2.2배)이 유효스택의 이만큼 이상이면 올인한다(남기는 칩으로는 접을 수 없다). range_table.JAM_SHARE와 같다
JAM_4BET_BB = 40  # 숙련된 성향은 스택이 이 BB 이상일 때 4벳 이상 올인에 vs_4bet.raise(QQ+·AK)로만 콜한다
DEEP_BB = 50  # 스택이 이 BB 이상이면 3벳 이상을 받아도 사리지 않는다(deep_call)
SUNK_SHARE = 0.25  # 이번 판에 시작 스택의 이만큼 넘게 넣었으면 아까워서 따라간다(sunk_cost)
CRY_ODDS = 0.25  # 콜에 필요한 승률이 이 이하인 약한 패의 콜(크라잉 콜)을 모르고 접는다(no_commit)


@dataclass(frozen=True)
class Style:
    name: str
    label: str  # 화면과 라벨 비교에 쓰는 한국어 이름
    weight: int  # 필드에서 만날 빈도(상대 비율). 조사된 자료가 없어 가정한 값이다.
    bet_strength: int  # 포스트플랍 밸류 베팅 최소 족보 등급
    call_strength: int  # 포스트플랍 콜 최소 족보 등급
    bluff: float  # 체크로 넘어왔을 때 블러프 베팅 확률
    call_down: float  # 약한 패로도 콜할 확률
    # 프리플랍 레인지 배율(콤보 수 기준, 1 = 기준 레인지)
    open_scale: float = 1.0  # 오픈·아이솔레이션
    call_scale: float = 1.0  # 오픈·3벳·4벳에 콜
    raise_scale: float = 1.0  # 3벳·4벳·스퀴즈
    limp_scale: float = 0.0  # 림프(0이면 림프하지 않는다)
    push_scale: float = 1.0  # 숏스택 올인
    extra_range: str = ""  # 오픈·콜·림프 레인지에 늘 더하는 핸드(레인지 표기)
    play_range: str = ""  # 자리와 상관없이 림프하거나 오픈에 콜하는 핸드(레인지 표기). 레이즈에는 쓰지 않는다
    # 포스트플랍 액션별 대응
    cbet: float | None = None  # 프리플랍 레이저로 플랍에서 체크를 받았을 때 블러프 C벳 확률(None이면 bluff)
    vs_cbet: float | None = None  # C벳을 받았을 때 약한 패로 따라갈 확률(None이면 call_down)
    vs_raise: int | None = None  # 내 베팅이 레이즈를 받았을 때 따라갈 최소 족보 등급(None이면 call_strength + 1)
    raise_donk: float = 0  # 프리플랍 레이저로 동크 베팅을 받았을 때 페어 이상이면 레이즈할 확률
    bet_size: float = 2 / 3  # 포스트플랍 베팅 크기(팟 대비)
    semi_bluff: float = 0.3  # 체크로 넘어왔을 때 드로우(아웃 8개 이상)로 베팅할 확률
    chase: bool = False  # 팟 오즈와 상관없이 드로우를 따라간다
    ace_magnet: bool = False  # A 원페어를 투 페어처럼 친다
    donk: float = 0  # 프리플랍 레이저보다 먼저 행동할 때 먼저 베팅할 확률
    tilt: bool = False  # 큰 팟을 잃으면 TILT_HANDS판 동안 매니악처럼 친다
    bluff_streets: int = 3  # 블러프하는 마지막 스트리트(1=플랍)
    river_call_down: float | None = None  # 리버에서만 쓰는 call_down
    buy_in: float = 1.0  # 캐시 게임 바이인 비율
    push_bb: int = 12  # 스택이 이 BB 이하면 올인 아니면 폴드
    trap: int = 99  # 이 족보 등급 이상이면 턴까지 체크·콜로 숨긴다
    check_raise: float = 0  # 페어 이상일 때 체크레이즈를 노리고 체크할 확률(숙련된 성향은 탑페어·오버페어·투페어 이상일 때)
    min_raise: bool = False  # 레이즈와 베팅을 최소 금액으로 한다
    scared: bool = False  # 판이 스택에 비해 커지면 몸을 사린다
    bubble_scale: float = 1.0  # 토너먼트 버블 근처에서 모든 프리플랍 레인지에 곱하는 배율
    # 홈게임 초보의 습관(확률). 0이면 하지 않는다.
    thin_value: float = 0  # 밸류 베팅 기준보다 한 등급 낮은 패로도 베팅할 확률
    loose_raise: float = 0  # play_range 핸드로 림프·콜 대신 레이즈할 확률(자리·앞의 오픈과 상관없이)
    chip_bluff: float = 0  # 블러프를 팟 대비가 아니라 큰 칩 1~3개로 할 확률
    sunk_cost: float = 0  # 이번 판에 많이 넣었으면(SUNK_SHARE) 접어야 할 패로도 따라갈 확률
    no_commit: float = 0  # 싸게 따라갈 수 있는(CRY_ODDS) 약한 패를 접을 확률
    short_fold: float = 0  # 숏스택(SHORT_BB)일 때 BB에서 레이즈에 콜할 패를 접을 확률
    deep_call: float = 0  # 딥스택(DEEP_BB)일 때 3벳 이상에 접어야 할 play_range 핸드로 콜할 확률
    savvy: float = 0  # 숙련도(0~1): 레귤러의 고급 플레이를 얼마나 자주 섞는지(SAVVY 설명). 0이면 하지 않는다


# 빈도(weight)는 레크리에이션 위주인 국내 펍 필드를 가정한 상대 비율이다.
TAG = Style("TAG", "TAG", 14, bet_strength=1, call_strength=1, bluff=0.15, call_down=0.0, semi_bluff=0.5,
            cbet=0.6, raise_donk=0.3, savvy=0.6)
LAG = Style("LAG", "LAG", 8, bet_strength=1, call_strength=1, bluff=0.35, call_down=0.1, semi_bluff=0.7,
            open_scale=1.6, call_scale=1.3, raise_scale=1.8, push_scale=1.3, cbet=0.75, raise_donk=0.5,
            savvy=0.8)
STATION = Style("STATION", "콜링 스테이션", 14, bet_strength=2, call_strength=1, bluff=0.02, call_down=0.6,
                semi_bluff=0.1, open_scale=0.2, call_scale=3.0, raise_scale=0.3, limp_scale=2.5,
                cbet=0.1, vs_cbet=0.7, vs_raise=1)
NIT = Style("NIT", "닛", 10, bet_strength=2, call_strength=2, bluff=0.03, call_down=0.0, semi_bluff=0.1,
            open_scale=0.45, call_scale=0.4, raise_scale=0.5, push_scale=0.6, cbet=0.3, vs_raise=3,
            savvy=0.3)
# 아무 패로나 레이즈하고 끝없이 몰아붙인다 (VPIP 40%+, PFR 30%+, 3벳 12%+ 수준).
MANIAC = Style("MANIAC", "매니악", 5, bet_strength=0, call_strength=1, bluff=0.7, call_down=0.3, bet_size=1.0,
               semi_bluff=0.9, open_scale=3.0, call_scale=2.5, raise_scale=4.0, push_scale=2.0,
               cbet=1.0, vs_raise=1, raise_donk=0.7)
# 좋은 패만 하지만 레이즈보다 콜로 따라가고, 강한 패가 아니면 베팅하지 않는다.
TIGHT_PASSIVE = Style("TIGHT_PASSIVE", "타이트 패시브", 14, bet_strength=2, call_strength=1, bluff=0.02,
                      call_down=0.0, bet_size=0.5, semi_bluff=0.05, open_scale=0.3, call_scale=0.9,
                      raise_scale=0.3, limp_scale=0.5, push_scale=0.7, cbet=0.2, vs_raise=3)
# 오픈과 C벳은 공격적이지만 반격(3벳, 레이즈)을 받으면 강한 패가 아니면 접는다.
GLASS_CANNON = Style("GLASS_CANNON", "유리대포", 8, bet_strength=1, call_strength=2, bluff=0.5, call_down=0.0,
                     semi_bluff=0.6, open_scale=1.6, call_scale=0.1, raise_scale=0.5, push_scale=0.8,
                     cbet=0.85, vs_raise=4, savvy=0.5)
# 림프와 콜이 많고 약한 패로도 따라가지만 끝까지 가지는 않는 약한 레크리에이션 플레이어.
FISH = Style("FISH", "피쉬", 22, bet_strength=1, call_strength=1, bluff=0.1, call_down=0.3, bet_size=0.5,
             semi_bluff=0.2, open_scale=0.4, call_scale=2.0, raise_scale=0.4, limp_scale=1.8,
             cbet=0.3, vs_cbet=0.4, vs_raise=1)
# 아주 느슨하게 큰 판을 벌인다. 거의 모든 패로 들어가고 크게 베팅하며 큰 베팅에도 콜한다 (VPIP 50%+).
WHALE = Style("WHALE", "고래", 5, bet_strength=1, call_strength=0, bluff=0.3, call_down=0.5, bet_size=1.2,
              semi_bluff=0.4, open_scale=1.0, call_scale=5.0, raise_scale=1.0, limp_scale=5.0, push_scale=1.5,
              cbet=0.5, vs_cbet=0.6, vs_raise=1)
# 솔버 없이 흉내만 낸 근사다. 블러프·세미블러프와 방어 콜을 고르게 섞는다.
BALANCED_REG = Style("BALANCED_REG", "균형형 레귤러(근사)", 1, bet_strength=1, call_strength=1, bluff=0.25,
                     call_down=0.3, semi_bluff=0.6, open_scale=1.2, call_scale=1.1, raise_scale=1.3,
                     cbet=0.55, vs_cbet=0.35, raise_donk=0.3, savvy=1.0)
# 아래 둘은 홈게임용이다(빈도 0: 무작위 필드에는 나오지 않고 구조 파일의 상대 구성으로만 앉는다).
# 홀덤을 처음 친다. 자리와 상관없이 그림 카드(A·K·Q·J) 한 장이나 포켓 페어면 림프·콜로 들어오고(57%),
# 레이즈는 QQ+·AK로만 한다. 페어가 되면 끝까지 가고 드로우도 따라가며 블러프는 거의 없다.
# 아래 습관은 확률로 섞인다: 아무 자리에서나 가끔 레이즈, 먼저 베팅(동크), 큰 칩 몇 개로 블러프, 많이 넣은 판은
# 아까워서 따라가고 싸게 따라갈 판은 접음, 숏스택이면 BB 디펜스를 너무 사리고 딥스택이면 3벳에도 따라감.
BEGINNER = Style("BEGINNER", "처음 치는 사람", 0, bet_strength=1, call_strength=1, bluff=0.05, call_down=0.4,
                 bet_size=0.5, semi_bluff=0.1, open_scale=0, call_scale=0.5, raise_scale=0.2, extra_range="QQ+, AKs, AKo",
                 play_range="22+, A2s+, A2o+, K2s+, K2o+, Q2s+, Q2o+, J2s+, J2o+", chase=True,
                 cbet=0.2, vs_cbet=0.5, vs_raise=1, donk=0.3, loose_raise=0.15, chip_bluff=0.8, sunk_cost=0.5,
                 no_commit=0.3, short_fold=0.4, deep_call=0.5)
# 조금 쳐 봤다. 자리와 상관없이 두 장 모두 T 이상이거나 포켓 페어면 들어오고(18%), 레이즈는 JJ+·AQ+로만 한다.
# 강한 패가 아니면 베팅하지 않지만 가끔 한 등급 낮은 패로도 밸류 베팅하고, 판이 커지면 몸을 사린다.
# 처음 치는 사람과 같은 습관을 더 낮은 확률로 갖는다(숏스택 BB 디펜스는 더 사린다).
NOVICE = Style("NOVICE", "조금 쳐본 사람", 0, bet_strength=2, call_strength=1, bluff=0.03, call_down=0.0,
               bet_size=0.5, semi_bluff=0.05, open_scale=0, call_scale=0.5, raise_scale=0.3,
               extra_range="JJ+, AQs+, AQo+", play_range="22+, ATs+, KTs+, QTs+, JTs, ATo+, KTo+, QTo+, JTo",
               cbet=0.3, vs_raise=3, scared=True, donk=0.15, thin_value=0.5, loose_raise=0.05, chip_bluff=0.5,
               sunk_cost=0.3, no_commit=0.4, short_fold=0.6, deep_call=0.3)
BASE_STYLES = (TAG, LAG, STATION, NIT, MANIAC, TIGHT_PASSIVE, GLASS_CANNON, FISH, WHALE, BALANCED_REG, BEGINNER, NOVICE)


@dataclass(frozen=True)
class Trait:
    """기본 성향에 덧붙는 습관. changes로 Style 필드 일부를 바꾼다."""

    name: str
    label: str
    chance: float  # 어울리는 기본 성향에 붙을 확률. 조사된 자료가 없어 가정한 값이다.
    fits: tuple[Style, ...]  # 논리적으로 어울리는 기본 성향
    changes: tuple[tuple[str, object], ...]


def trait(name, label, chance, fits, **changes) -> Trait:
    return Trait(name, label, chance, fits, tuple(changes.items()))


LOOSE_PASSIVE = (FISH, STATION, WHALE, BEGINNER)
# 드로우라면 팟 오즈와 상관없이 끝까지 따라간다.
DRAW_CHASER = trait("DRAW_CHASER", "드로우 체이서", 0.3, LOOSE_PASSIVE + (LAG, MANIAC), chase=True)
# A가 들어 있으면 아무 패나 들어가고, A 원페어에 집착한다.
ACE_MAGNET = trait("ACE_MAGNET", "에이스 매그넷", 0.25, LOOSE_PASSIVE + (TIGHT_PASSIVE,),
                   extra_range="A2s+, A2o+", ace_magnet=True)
# 프리플랍 레이저 앞에서 먼저 베팅(동크 베팅)으로 나간다.
DONK_BETTOR = trait("DONK_BETTOR", "동크 베터", 0.25, LOOSE_PASSIVE + (TIGHT_PASSIVE,), donk=0.6)
# 큰 팟을 잃으면 한동안 매니악처럼 친다.
TILTER = trait("TILTER", "틸터", 0.2, (TAG, LAG, NIT, TIGHT_PASSIVE, GLASS_CANNON, BALANCED_REG), tilt=True)
# 아래는 드물게 붙는 습관이다.
# C벳까지는 하지만 플랍이 안 맞으면 턴부터 포기하고, C벳을 받으면 맞지 않은 패는 접는다.
FIT_OR_FOLD = trait("FIT_OR_FOLD", "핏 오어 폴드", 0.1, (TAG, LAG, NIT, GLASS_CANNON),
                    bluff_streets=1, cbet=0.8, vs_cbet=0.0)
# 리버 베팅은 블러프로 의심해 자주 콜한다.
HERO_CALLER = trait("HERO_CALLER", "히어로 콜러", 0.05, (TAG, LAG, BALANCED_REG), river_call_down=0.7)
# 캐시 게임에서 바이인의 25%만 사서 올인 아니면 폴드로 친다.
SHORT_STACKER = trait("SHORT_STACKER", "숏스태커", 0.05, (TAG, NIT, TIGHT_PASSIVE), buy_in=0.25, push_bb=25)
# 트립스 이상이면 턴까지 체크·콜로 숨겼다가 리버에서 레이즈한다.
TRAPPER = trait("TRAPPER", "트래퍼", 0.05, (TIGHT_PASSIVE, NIT, FISH, STATION), trap=3)
# 페어 이상이면 체크했다가 베팅이 오면 레이즈한다(숙련된 성향은 탑페어·오버페어·투페어 이상일 때만).
CHECK_RAISER = trait("CHECK_RAISER", "체크레이저", 0.05, (TAG, LAG, MANIAC, BALANCED_REG), check_raise=0.6)
# 오픈, 레이즈, 베팅을 모두 최소 금액으로 한다.
MIN_RAISER = trait("MIN_RAISER", "민레이저", 0.05, (FISH, STATION, TIGHT_PASSIVE, TAG, BEGINNER), min_raise=True)
# 판이 스택에 비해 커지면 갑자기 몸을 사린다.
SCARED_MONEY = trait("SCARED_MONEY", "겁먹은 돈", 0.05, (NIT, TIGHT_PASSIVE, FISH, TAG), scared=True, vs_raise=3)
# 토너먼트 버블 근처에서 극단적으로 조인다.
BUBBLE_NIT = trait("BUBBLE_NIT", "버블 닛", 0.05, (TAG, NIT, TIGHT_PASSIVE, BALANCED_REG), bubble_scale=0.35)
TRAITS = (DRAW_CHASER, ACE_MAGNET, DONK_BETTOR, TILTER, FIT_OR_FOLD, HERO_CALLER, SHORT_STACKER, TRAPPER,
          CHECK_RAISER, MIN_RAISER, SCARED_MONEY, BUBBLE_NIT)
# 함께 붙으면 모순되는 습관
CONFLICTS = {frozenset({FIT_OR_FOLD, DRAW_CHASER}), frozenset({FIT_OR_FOLD, HERO_CALLER})}
MAX_TRAITS = 2

# 라벨 편집에 보이는 이름. 기본 성향은 빈도 5 이상, 습관은 확률 0.2 이상이면 바로 보인다.
LABELS = [s.label for s in BASE_STYLES] + [t.label for t in TRAITS]
MAJOR_LABELS = [s.label for s in BASE_STYLES if s.weight >= 5] + [t.label for t in TRAITS if t.chance >= 0.2]
JOIN = " + "  # 성향과 습관을 잇는 표기(예: '피쉬 + 드로우 체이서')


def combine(base: Style, *traits: Trait) -> Style:
    """기본 성향에 습관을 덧붙인 성향. 이름과 라벨은 'FISH+DRAW_CHASER', '피쉬 + 드로우 체이서'처럼 잇는다."""
    changes = {key: value for t in traits for key, value in t.changes}
    name = "+".join([base.name] + [t.name for t in traits])
    label = JOIN.join([base.label] + [t.label for t in traits])
    return replace(base, name=name, label=label, **changes)


def random_style(rng: random.Random) -> Style:
    """기본 성향은 빈도(weight)대로 뽑고, 어울리는 습관을 확률(chance)대로 최대 MAX_TRAITS개 붙인다."""
    base = rng.choices(BASE_STYLES, weights=[s.weight for s in BASE_STYLES])[0]
    candidates = [t for t in TRAITS if base in t.fits]
    rng.shuffle(candidates)
    chosen: list[Trait] = []
    for t in candidates:
        if len(chosen) < MAX_TRAITS and rng.random() < t.chance and all(
                frozenset({t, c}) not in CONFLICTS for c in chosen):
            chosen.append(t)
    chosen.sort(key=TRAITS.index)
    return combine(base, *chosen)


def style_of(spec: str) -> Style:
    """'FISH+DRAW_CHASER'처럼 기본 성향 이름과 습관 이름을 +로 이은 표기를 성향으로 바꾼다(게임별 상대 구성에 쓴다)."""
    base, *rest = [part.strip() for part in spec.split("+")]
    bases = {s.name: s for s in BASE_STYLES}
    traits = {t.name: t for t in TRAITS}
    if base not in bases or any(name not in traits for name in rest):
        raise ValueError(f"모르는 성향: {spec}")
    chosen = [traits[name] for name in rest]
    if any(bases[base] not in t.fits for t in chosen):
        raise ValueError(f"어울리지 않는 습관: {spec}")
    return combine(bases[base], *chosen)


# 레인지 키 → 어느 배율을 쓰는지, 성향의 extra_range를 더하는지
RANGE_SCALES = {
    "open": ("open_scale", True), "limpers.raise": ("open_scale", True), "limp.call": ("limp_scale", True),
    "vs_open.raise": ("raise_scale", False), "vs_open.call": ("call_scale", True),
    "squeeze.raise": ("raise_scale", False),
    "vs_3bet.raise": ("raise_scale", False), "vs_3bet.call": ("call_scale", False),
    "vs_4bet.raise": ("raise_scale", False), "vs_4bet.call": ("call_scale", False),
    "short.push": ("push_scale", False), "short.call": ("push_scale", False),
    "limp.sb": ("open_scale", True), "short.push_sb": ("push_scale", False),
    "tree.raise": ("raise_scale", False), "tree.call": ("call_scale", False),
    "overcall.call": ("call_scale", False), "reshove": ("push_scale", False),
}


DEPTHS = RANGES["depth"]  # 유효스택 구간(깊은 쪽부터)
PUSH = "push"  # 성향의 push_bb 이하 푸시폴드 구간
ANTE_OPEN_BB = 2.2  # 앤티가 있으면 오픈(아이솔레이션 포함)을 이 BB보다 크게 하지 않는다. MTT 레귤러는 앤티가 생기면 오픈을 줄인다(가정값)


def open_size(state: State, depth: str) -> float:
    """오픈 크기(BB): 유효스택 구간의 open_bb, 앤티가 있으면 ANTE_OPEN_BB 이하."""
    size = DEPTHS[depth]["open_bb"]
    return min(size, ANTE_OPEN_BB) if any(state.antes) else size
DEPTH_SCALES = {"open_scale": "open", "limp_scale": "open", "call_scale": "call", "raise_scale": "raise"}


def effective_stack(state: State, player: int) -> int:
    """내 스택과, 폴드하지 않은 상대 중 가장 큰 스택 가운데 작은 쪽(이번 스트리트에 낸 베팅 포함).

    프리플랍에서 풀 레이즈가 나왔으면 마지막 풀 레이즈 금액 이상을 낸 상대(레이저와 그 콜러)만 본다.
    10BB 올인을 받았을 때 뒤에 남은 깊은 블라인드 때문에 100BB 레인지로 콜하지 않게 한다.
    풀 레이즈가 안 되는 짧은 올인은 preflop_spot처럼 레이즈로 치지 않는다.
    """
    def total(i):
        return state.stacks[i] + state.bets[i]
    others = [i for i in range(len(state.stacks)) if i != player and state.statuses[i]]
    level = _preflop_actions(state)[3]
    raised = [i for i in others if state.bets[i] >= level] if level else []
    return min(total(player), max(total(i) for i in raised or others))


def stack_depth(style: Style, effective_bb: float) -> str:
    """유효스택(BB)이 속한 구간 이름: 'deep', 'mid', 'short', 'push'."""
    if effective_bb <= style.push_bb:
        return PUSH
    return next(name for name, depth in DEPTHS.items() if effective_bb >= depth["min_bb"])


def depth_label(style: Style, depth: str) -> str:
    return f"푸시폴드 {style.push_bb}BB 이하" if depth == PUSH else DEPTHS[depth]["label"]


@cache
def style_range(style: Style, key: str, sub: str = "", bubble: bool = False, depth: str = "mid") -> frozenset[str]:
    """성향·유효스택 배율을 적용한 레인지. key는 'open', 'vs_open.call' 같은 RANGE_SCALES의 키, sub는 포지션이다."""
    table, action = key.split(".") if "." in key else (key, "")
    data = RANGES[table]
    for part in sub.split(".") if sub else ():  # 'EP.BB'처럼 점으로 여러 단계를 고른다
        data = data[part]
    base = parse(data[action] if action else data)
    field, with_extra = RANGE_SCALES[key]
    factor = getattr(style, field) * (style.bubble_scale if bubble else 1)
    if field in DEPTH_SCALES:
        factor *= DEPTHS[depth][DEPTH_SCALES[field]]
    hands = scale(base, factor) if factor else frozenset()
    if with_extra and style.extra_range:
        hands |= parse(style.extra_range)
    if key in ("limp.call", "vs_open.call") and style.play_range:
        hands |= parse(style.play_range)
    return hands


def seat_position(state: State, index: int) -> str:
    """index번 플레이어의 레인지 자리 이름(SEATS_FROM_BUTTON 키, SB, BB, BTN/SB).

    헤즈업은 0번이 BB, 1번이 버튼·SB이고, 데드 SB면 0번이 BB다. 화면에 보이는 이름은 simulations.human.position이다.
    """
    count = len(state.stacks)
    dead_sb = dead_small_blind(state.blinds_or_straddles)
    if count == 2:
        return ("BB", "BTN/SB")[index]
    if index == 0 and not dead_sb:
        return "SB"
    if index == (0 if dead_sb else 1):
        return "BB"
    return SEATS_FROM_BUTTON[min(count - 1 - index, len(SEATS_FROM_BUTTON) - 1)]


def vs_open_key(opener_pos: str, my_pos: str) -> str:
    """오픈을 받았을 때 쓸 vs_open 키('EP.BB' 꼴). 블라인드가 아니면 오픈한 사람 뒤의 콜드콜(IP)로 보고,
    CO·BTN 전용 표(LATE)가 있으면 그것을 쓴다."""
    opener = OPENER_GROUP[opener_pos]
    table = RANGES["vs_open"][opener]
    me = my_pos if my_pos in ("SB", "BB") else "LATE" if my_pos in ("CO", "BTN") and "LATE" in table else "IP"
    return f"{opener}.{me if me in table else next(iter(table))}"  # 오픈한 사람 앞의 림퍼 등은 가까운 표로 대신한다


def preflop_spot(state: State) -> tuple[int, int, int]:
    """프리플랍에서 지금까지의 (레이즈 수, 레이즈 전 림퍼 수, 마지막 레이즈 뒤 콜러 수).

    직전 레이즈만큼 올리지 못한 짧은 올인은 레이즈로 세지 않는다(액션을 다시 열지 않는다).
    """
    return _preflop_actions(state)[:3]


def _preflop_actions(state: State) -> tuple[int, int, int, int, list[int]]:
    """preflop_spot의 세 값, 마지막 풀 레이즈 금액(없으면 0), 풀 레이즈한 플레이어 순서."""
    raises = limpers = callers = full = 0
    raisers = []
    level = increment = max(state.blinds_or_straddles)
    for operation in state.operations:
        if isinstance(operation, CompletionBettingOrRaisingTo):
            if operation.amount - level >= increment:
                raises += 1
                callers = 0
                increment = operation.amount - level
                full = operation.amount
                raisers.append(operation.player_index)
            level = max(level, operation.amount)
        elif isinstance(operation, CheckingOrCalling):
            if raises:
                callers += 1
            else:
                limpers += 1
    return raises, limpers, callers, full, raisers


def preflop_raises(state: State) -> tuple[list[tuple[int, int, int]], int]:
    """프리플랍 풀 레이즈의 (작업 순번, 플레이어, 레이즈 금액) 순서와 오픈과 3벳 사이의 콜 수. 짧은 올인은 레이즈로 세지 않는다."""
    raises, between = [], 0
    level = increment = max(state.blinds_or_straddles)
    for k, operation in enumerate(state.operations):
        if isinstance(operation, BoardDealing):
            break
        if isinstance(operation, CompletionBettingOrRaisingTo):
            if operation.amount - level >= increment:
                increment = operation.amount - level
                raises.append((k, operation.player_index, operation.amount))
            level = max(level, operation.amount)
        elif isinstance(operation, CheckingOrCalling) and len(raises) == 1:
            between += 1
    return raises, between


def three_bet_ratio(state: State) -> float:
    """3벳이 표준 크기(BIG_3BET 설명)의 몇 배인가."""
    raises, between = preflop_raises(state)
    return raises[1][2] / (raises[0][2] * (3 + between))


def _lone_shover(state: State) -> int | None:
    """프리플랍에서 한 명만 베팅했고 그게 올인이며 아직 아무도 콜하지 않았으면 그 플레이어(짧은 올인 포함)."""
    bets = [k for k, op in enumerate(state.operations) if isinstance(op, CompletionBettingOrRaisingTo)]
    if len(bets) != 1:
        return None
    shover = state.operations[bets[0]].player_index
    called = any(isinstance(op, CheckingOrCalling) for op in state.operations[bets[0]:])
    return None if state.stacks[shover] or called else shover


def previous_aggressor(state: State) -> int | None:
    """지난 스트리트에서 마지막으로 베팅·레이즈한 플레이어(플랍이면 프리플랍 레이저). 아무도 안 했으면 None."""
    previous = current = None
    for operation in state.operations:
        if isinstance(operation, BoardDealing):
            previous, current = current, None
        elif isinstance(operation, CompletionBettingOrRaisingTo):
            current = operation.player_index
    return previous


def faced_bets(state: State) -> list[tuple[int, bool]]:
    """포스트플랍에서 벳·레이즈를 받고 행동한 (플레이어, 접었는가) 목록. 상대 관찰에 쓴다."""
    return hand_notes(state)["faced"]


def hand_notes(state: State) -> dict:
    """끝난 판에서 누구나 볼 수 있는 정보(상대 관찰용).

    faced: 포스트플랍에서 벳·레이즈를 받고 행동한 (플레이어, 접었는가)
    vpip: 프리플랍에 자발적으로 칩을 넣은(콜·레이즈) 플레이어
    check_raise: 포스트플랍에서 체크한 뒤 같은 스트리트에서 벳을 받은 (플레이어, 체크레이즈했는가)
    river_bets: 리버의 마지막 벳·레이즈 {플레이어: 벳 전 팟 이상(오버벳)인가}
    shown: 쇼다운에서 공개한 카드 {플레이어: ['As', 'Kd']}
    vs_big_3bet: 오프너가 큰 3벳(BIG_3BET)을 받고 행동한 (오프너, 접었는가)
    big_3bet_shown: 큰 3벳한 사람이 쇼다운에서 공개한 (플레이어, 밸류(THREE_BET_VALUE)였는가)
    vs_4bet: 3벳한 사람이 4벳을 받고 행동한 (플레이어, 접었는가)
    """
    notes = {"faced": [], "vpip": set(), "check_raise": [], "river_bets": {}, "shown": {}, "vs_big_3bet": [],
             "big_3bet_shown": [], "vs_4bet": []}
    bets, pot, street, checked = {}, 0, 0, set()
    for op in state.operations:
        if isinstance(op, BoardDealing):
            street, bets, checked = street + 1, {}, set()
        elif isinstance(op, AntePosting):
            pot += op.amount
        elif isinstance(op, BlindOrStraddlePosting):
            pot += op.amount
            bets[op.player_index] = op.amount
        elif isinstance(op, HoleCardsShowingOrMucking) and op.hole_cards:
            notes["shown"][op.player_index] = [repr(c) for c in op.hole_cards]
        elif isinstance(op, (Folding, CheckingOrCalling, CompletionBettingOrRaisingTo)):
            i = op.player_index
            level = max(bets.values(), default=0)
            facing = level > bets.get(i, 0)
            raising = isinstance(op, CompletionBettingOrRaisingTo)
            if street == 0 and not isinstance(op, Folding) and (facing or raising):
                notes["vpip"].add(i)
            if street and facing:
                notes["faced"].append((i, isinstance(op, Folding)))
                if i in checked:
                    notes["check_raise"].append((i, raising))
                    checked.discard(i)
            if street and not facing and isinstance(op, CheckingOrCalling):
                checked.add(i)
            if raising:
                if street == 3:
                    notes["river_bets"][i] = op.amount - level >= pot
                pot += op.amount - bets.get(i, 0)
                bets[i] = op.amount
            elif isinstance(op, CheckingOrCalling):
                pot += op.amount
                bets[i] = bets.get(i, 0) + op.amount

    def reply(start, player):  # start번 작업 뒤 player의 첫 프리플랍 행동이 폴드인가(행동하지 않았으면 None)
        for op in state.operations[start + 1:]:
            if isinstance(op, BoardDealing):
                return None
            if isinstance(op, (Folding, CheckingOrCalling, CompletionBettingOrRaisingTo)) and op.player_index == player:
                return isinstance(op, Folding)
        return None
    raises, _ = preflop_raises(state)
    if len(raises) >= 2:
        (_, opener, _), (at, three, _) = raises[:2]
        if three_bet_ratio(state) >= BIG_3BET:
            if reply(at, opener) is not None:
                notes["vs_big_3bet"].append((opener, reply(at, opener)))
            if three in notes["shown"]:
                shown = Card.parse("".join(notes["shown"][three]))  # 끝난 판은 홀 카드가 비어 있어 공개된 카드로 센다
                notes["big_3bet_shown"].append((three, hand_class(shown) in THREE_BET_VALUE))
        if len(raises) >= 3 and reply(raises[2][0], three) is not None:
            notes["vs_4bet"].append((three, reply(raises[2][0], three)))
    return notes


def street_actions(state: State) -> list[tuple[int, bool]]:
    """지금 스트리트에서 행동한 (플레이어, 베팅·레이즈였는지) 순서. 폴드는 뺀다."""
    actions = []
    for operation in state.operations:
        if isinstance(operation, BoardDealing):
            actions = []
        elif isinstance(operation, (CompletionBettingOrRaisingTo, CheckingOrCalling)):
            actions.append((operation.player_index, isinstance(operation, CompletionBettingOrRaisingTo)))
    return actions


class StyleBot:
    def __init__(self, style: Style, rng: random.Random):
        self.style = style  # 실제 성향. 틸트 중에도 바뀌지 않는다.
        self.rng = rng
        self.tilt_hands = 0
        self.on_bubble = False
        self._seat = None  # 이번 판에서 내 자리(행동했을 때만 안다)
        self._check_raise = None  # 체크레이즈를 노리고 체크한 (판, 스트리트)
        self._now = style  # 이번 결정에 쓰는 성향(버블 압박을 반영한다)
        self._bet_streets: set[int] = set()  # 이번 판에 내가 베팅·레이즈한 포스트플랍 스트리트
        self._drew = False  # 이번 판 턴에 드로우(아웃 8개 이상)가 있었다
        self._turn_xr = False  # 이번 판 턴에 체크레이즈했다(XR_BLUFF 설명)
        self._names = None  # 이번 판의 자리별 이름(hand_start)
        self.reads: dict[str, list[int]] = {}  # 상대 이름 → [포스트플랍에서 받은 벳, 그중 폴드]
        self.notes: dict[str, Counter] = {}  # 상대 이름 → 2단계 관찰(본 판, VPIP, 체크레이즈, 공개된 리버 벳)

    def hand_start(self, names: list[str], state: State) -> None:
        self._names = names

    def tag(self, name: str) -> str | None:
        """관찰한 상대의 태그(TAG_OVERFOLD, TAG_STATION). 표본이 적거나 중간이면 None."""
        faced, folded = self.reads.get(name, (0, 0))
        if faced < READ_MIN:
            return None
        rate = (folded + READ_PRIOR * READ_WEIGHT) / (faced + READ_WEIGHT)
        return TAG_OVERFOLD if rate >= OVERFOLD_AT else TAG_STATION if rate <= STATION_AT else None

    def tags(self, name: str) -> set[str]:
        """관찰한 상대의 모든 태그(1단계 tag와 2단계 TAG_TIGHT·TAG_CHECK_RAISER·TAG_BLUFFER·TAG_HONEST·TAG_POLAR,
        3벳 크기의 TAG_FOLD_BIG_3BET·TAG_CALL_BIG_3BET·TAG_BIG_3BET_VALUE·TAG_BIG_3BET_BLUFF)."""
        n = self.notes.get(name, Counter())
        found = {self.tag(name)} - {None}
        if n["hands"] >= TIGHT_HANDS and n["vpip"] <= TIGHT_VPIP * n["hands"]:
            found.add(TAG_TIGHT)
        if n["cr"] >= CHECK_RAISES and n["cr"] >= CHECK_RAISE_AT * n["cr_chances"]:
            found.add(TAG_CHECK_RAISER)
        if n["river_shown"] >= BLUFFER_SHOWN and n["river_air"] >= BLUFFER_AT * n["river_shown"]:
            found.add(TAG_BLUFFER)
        if n["river_shown"] >= HONEST_SHOWN and not n["river_air"]:
            found.add(TAG_HONEST)
        if n["big_shown"] >= POLAR_SHOWN and n["big_air"] and n["big_value"]:
            found.add(TAG_POLAR)
        if n["3b_big"] >= BIG_3BET_SEEN:
            rate = n["3b_big_fold"] / n["3b_big"]
            if rate >= BIG_FOLD_AT:
                found.add(TAG_FOLD_BIG_3BET)
            elif rate <= BIG_CALL_AT:
                found.add(TAG_CALL_BIG_3BET)
        if n["3b_big_shown"] > n["3b_big_value"]:
            found.add(TAG_BIG_3BET_BLUFF)
        elif n["3b_big_shown"] >= VALUE_SHOWN:
            found.add(TAG_BIG_3BET_VALUE)
        return found

    def four_bet_fold(self, name: str) -> float | None:
        """상대가 3벳한 뒤 4벳을 받았을 때 접을 확률(사전값을 섞는다). 본 적이 FOUR_BET_SEEN번보다 적으면 None."""
        n = self.notes.get(name, Counter())
        if n["4b_faced"] < FOUR_BET_SEEN:
            return None
        return (n["4b_fold"] + FOUR_BET_PRIOR * FOUR_BET_WEIGHT) / (n["4b_faced"] + FOUR_BET_WEIGHT)

    @property
    def playing(self) -> Style:
        """지금 쓰는 성향. 틸트 중이면 매니악처럼 친다."""
        return MANIAC if self.tilt_hands else self.style

    def buy_in_amount(self, amount: int) -> int:
        return max(CHIP_UNIT, round(amount * self.style.buy_in / CHIP_UNIT) * CHIP_UNIT)

    def bubble(self, on: bool) -> None:
        self.on_bubble = on

    def hand_over(self, state: State) -> None:
        if self.style.savvy and self._names:  # 내가 들어가지 않은 판도 본다
            for i, folded in faced_bets(state):  # 내 기록도 쌓이지만 노리는 건 상대뿐이다
                read = self.reads.setdefault(self._names[i], [0, 0])
                read[0] += 1
                read[1] += folded
            notes = hand_notes(state)
            board = [repr(c) for c in state.get_board_cards(0)]
            for i, name in enumerate(self._names):
                note = self.notes.setdefault(name, Counter())
                note["hands"] += 1
                note["vpip"] += i in notes["vpip"]
            for i, raised in notes["check_raise"]:
                note = self.notes[self._names[i]]
                note["cr_chances"] += 1
                note["cr"] += raised
            for i, big in notes["river_bets"].items():
                if i in notes["shown"] and len(board) == 5:
                    strength = hand_strength(notes["shown"][i], board)
                    note = self.notes[self._names[i]]
                    note["river_shown"] += 1
                    note["river_air"] += strength == 0
                    if big:
                        note["big_shown"] += 1
                        note["big_air"] += strength == 0
                        note["big_value"] += strength >= 2
            for i, folded in notes["vs_big_3bet"]:
                note = self.notes[self._names[i]]
                note["3b_big"] += 1
                note["3b_big_fold"] += folded
            for i, value in notes["big_3bet_shown"]:
                note = self.notes[self._names[i]]
                note["3b_big_shown"] += 1
                note["3b_big_value"] += value
            for i, folded in notes["vs_4bet"]:
                note = self.notes[self._names[i]]
                note["4b_faced"] += 1
                note["4b_fold"] += folded
        if self.tilt_hands:
            self.tilt_hands -= 1
        if self.style.tilt and self._seat is not None:
            start = state.starting_stacks[self._seat]
            if start - state.stacks[self._seat] >= TILT_LOSS * start:
                self.tilt_hands = TILT_HANDS
        self._seat = None
        self._check_raise = None
        self._bet_streets = set()
        self._drew = False
        self._turn_xr = False

    def act(self, state: State) -> None:
        self._seat = state.actor_index
        self._now = self.playing
        street, before = state.street_index, len(state.operations)
        if street == 0:
            self._preflop(state)
        else:
            self._postflop(state)
        if street and isinstance(state.operations[before], CompletionBettingOrRaisingTo):
            self._bet_streets.add(street)  # 배럴·미스된 드로우 블러프 판단에 쓴다

    def _chance(self, probability: float) -> bool:
        return probability > 0 and self.rng.random() < probability

    def _bet(self, state: State, street: int, polar: bool, small: bool = False) -> float:
        """베팅 크기. 숙련된 성향은 플랍에서 마른 보드·페어 보드는 작게, 젖은 보드는 크게, 리버에서 강한 패나 블러프는 가끔 오버벳한다.
        페어 플랍은 무늬가 둘이어도 정적이고 레이저에게 유리해서 작게 자주 친다. small이면(콜러의 넛 어드밴티지) 플랍에서 작게 친다."""
        s = self.playing
        pot = state.total_pot_amount
        if s.savvy:
            if street == 1:
                board = [repr(c) for c in state.get_board_cards(0)]
                paired = len({c[0] for c in board}) < len(board)
                return pot * (DRY_BET if dry_flop(board) or paired or small else WET_BET)
            if street == 3 and polar and self._chance(OVERBET_CHANCE * s.savvy):
                return pot * OVERBET
        return pot * s.bet_size

    def _savvy_bluff(self, street: int, strength: int, outs: int, semi_bluff: float, opponents: int,
                     cards: list[str]) -> bool:
        """숙련된 성향의 계획된 블러프: 거트샷 세미블러프, 겁나는 턴 카드에 배럴, 리버에서 놓친 드로우로 블러프."""
        s = self.playing
        if not s.savvy or street > s.bluff_streets:
            return False
        multi = MULTIWAY_BLUFF ** (opponents - 1)
        if 4 <= outs < 8 and self._chance(GUTSHOT_SEMI * semi_bluff):
            return True
        if street == 2 and strength == 0 and 1 in self._bet_streets and scare_turn(cards):
            return self._chance(BARREL * s.savvy * multi)
        return (street == 3 and strength == 0 and self._drew and 2 in self._bet_streets
                and self._chance(MISSED_DRAW_BLUFF * s.savvy * multi))

    def _bluff_bet(self, state: State, bet: float) -> float:
        """블러프 크기. chip_bluff 확률로 팟과 상관없이 팟 이하에서 가장 큰 칩 1~3개를 낸다."""
        if not self._chance(self.playing.chip_bluff):
            return bet
        pot = state.total_pot_amount
        unit = chip_unit(state)  # 컬러업으로 없어진 칩은 쓰지 않는다
        chip = max((c for c in CHIPS if unit <= c <= pot), default=unit)
        return chip * self.rng.randint(1, 3)

    def _raise_to(self, state: State, amount: float) -> None:
        if not state.can_complete_bet_or_raise_to():
            state.check_or_call()
            return
        low = state.min_completion_betting_or_raising_to_amount
        high = state.max_completion_betting_or_raising_to_amount
        amount = round(amount / chip_unit(state)) * chip_unit(state)
        if self.playing.min_raise and amount < high:
            amount = low
        state.complete_bet_or_raise_to(min(max(amount, low), high))

    def _four_bet_to(self, state: State) -> float:
        """4벳 크기: 3벳의 2.2배. 유효스택의 JAM_SHARE 이상이면 올인(4벳 셔브)."""
        player = state.actor_index
        to = 2.2 * max(state.bets)
        return state.stacks[player] + state.bets[player] if to >= JAM_SHARE * effective_stack(state, player) else to

    def _four_bet_bluff_ev(self, state: State, three_bettor: int) -> float:
        """4벳 블러프(_four_bet_to)의 기대값(칩). 3벳한 사람의 4벳 폴드율을 모르면 -1."""
        fold = self.four_bet_fold(self._names[three_bettor]) if self._names else None
        if fold is None:
            return -1
        risk = self._four_bet_to(state) - state.bets[state.actor_index]
        return fold * state.total_pot_amount - (1 - fold) * risk

    def _fold_or_check(self, state: State) -> None:
        if state.can_fold():
            state.fold()
        else:
            state.check_or_call()

    def _range(self, key: str, sub: str = "") -> frozenset[str]:
        return style_range(self._now, key, sub, self.on_bubble, self._depth)

    def _bubble_style(self, state: State, player: int, raisers: list[int]) -> Style:
        """버블에서 숙련된 성향의 압박: 테이블 칩리더는 오픈·3벳을 넓히고, 나를 덮는 사람의 레이즈를 받은 쪽은 콜을 좁힌다."""
        s = self.playing
        if not (self.on_bubble and s.savvy):
            return s
        totals = [st + b for st, b in zip(state.stacks, state.bets)]
        mine, others = totals[player], sorted(totals[:player] + totals[player + 1:], reverse=True)
        if mine >= BUBBLE_BIG * others[0]:
            k = 1 + BUBBLE_PRESSURE * s.savvy
            return replace(s, open_scale=s.open_scale * k, raise_scale=s.raise_scale * k)
        if raisers and totals[raisers[-1]] >= mine:
            return replace(s, call_scale=s.call_scale * (1 - BUBBLE_CAUTION * s.savvy))
        return s

    def _steal_wide(self, state: State, player: int) -> bool:
        """숙련된 성향이 앞이 모두 폴드한 자리에서, 뒤에 남은 사람이 모두 타이트하다고 관찰했다(블라인드 스틸을 넓힌다)."""
        behind = [i for i in state.actor_indices if i != player]
        return bool(self._now.savvy and self._names and behind
                    and all(TAG_TIGHT in self.tags(self._names[i]) for i in behind))

    def _position_call(self, state: State, player: int, group: str, opener: int, callers: int) -> frozenset[str]:
        """블라인드가 아닌 자리에서 오픈을 받았을 때의 콜 레인지. 숙련된 성향은 깊으면 임플라이드 오즈 콜을 더한다(IMPLIED_BEHIND)."""
        hands = self._range("vs_open.call", group)
        behind = sum(1 for i in state.actor_indices if i not in (player, opener))
        deep = effective_stack(state, player) >= OVERCALL_DEPTH * state.checking_or_calling_amount
        if self._now.savvy and not callers and behind <= IMPLIED_BEHIND and deep:
            hands = hands | self._range("overcall.call")
        return hands

    def _shove_call(self, state: State, player: int, shover: int, hand: str) -> bool:
        """짧은 올인 하나를 받았을 때 콜할지: 팟오즈로 판단한다(SHOVE_COVER 설명)."""
        s = self.playing
        to_call = state.checking_or_calling_amount
        price = to_call / (state.total_pot_amount + to_call)
        need = price / s.push_scale ** 0.5 if s.push_scale else 1
        if state.stacks[player] + state.bets[player] >= SHOVE_COVER * state.bets[shover]:
            need -= SHOVE_BUST_EDGE
        elif self.on_bubble:
            need /= s.bubble_scale
        table = "push_sb" if seat_position(state, shover) in ("SB", "BTN/SB") else "push"
        return BLIND_EQUITY[table][hand] >= need or hand in self._range("short.call")

    def _blind_call(self, state: State, pos: str, group: str, opener: str, callers: int) -> frozenset[str]:
        """블라인드에서 오픈을 받았을 때의 콜 레인지: 팟오즈로 받는다(BLIND_EQUITY 설명)."""
        s = self.playing
        posted = sorted(b for b in state.blinds_or_straddles if b)
        if pos == "SB" and posted[0] == posted[-1]:  # 동전 블라인드: SB도 1BB를 다 냈으므로 BB처럼 받는다
            pos, group = "BB", group.replace(".SB", ".BB")
        style = replace(s, call_scale=max(s.call_scale, BLIND_CALL_FLOOR))
        depth = "mid" if self._depth == "short" else self._depth
        hands = style_range(style, "vs_open.call", group, self.on_bubble, depth)
        to_call = state.checking_or_calling_amount
        price = to_call / (state.total_pot_amount + to_call)
        need = price / style.call_scale ** 0.5 / (s.bubble_scale if self.on_bubble else 1)
        real = (BLIND_SB_REALIZE if pos == "SB" else 1) * BLIND_CALLER_REALIZE ** callers
        equity = BLIND_EQUITY.get(opener, BLIND_EQUITY["LJ"])  # BB의 레이즈(림퍼 아이솔레이션)는 중반 오픈처럼 본다
        return hands | {h for h, e in equity.items() if e * blind_realization(h, e) * real >= need}

    def _preflop(self, state: State) -> None:
        s = self.playing
        player = state.actor_index
        bb = max(state.blinds_or_straddles)
        hand = hand_class(state.hole_cards[player])
        stack = state.stacks[player] + state.bets[player]
        top_bet = max(state.bets)
        raises, limpers, callers, _, raisers = _preflop_actions(state)
        effective_bb = effective_stack(state, player) / bb
        self._depth = stack_depth(s, effective_bb)
        pos = seat_position(state, player)
        s = self._now = self._bubble_style(state, player, raisers)

        def raise_by(amount):
            self._raise_to(state, amount)

        steal = pos == "SB" and raises == limpers == 0  # 앞이 모두 폴드해 BB 한 명만 남았다(블라인드 대 블라인드)
        jammer = next((i for i, status in enumerate(state.statuses)  # 가장 크게 건 사람이 올인했다
                       if raises and status and i != player and not state.stacks[i] and state.bets[i] == top_bet), None)
        if (s.savvy and raises == limpers == 0 and pos not in ("SB", "BB", "BTN/SB") and effective_bb <= LIMP_SHOVE_BB
                and hand in PREMIUMS and self._chance(LIMP_TRAP * s.savvy)):
            state.check_or_call()  # 림프 셔브: 프리미엄으로 림프했다가 레이즈가 오면 올인한다(푸시폴드·리쉬브 레인지가 받는다)
        elif self._depth == PUSH:
            shover = _lone_shover(state)
            if shover is not None:
                play = self._shove_call(state, player, shover, hand)
            else:
                play = hand in self._range("short.call" if raises else "short.push_sb" if steal else "short.push")
            if not play:
                self._fold_or_check(state)
            elif (raises or shover is not None) and stack > effective_stack(state, player):
                state.check_or_call()  # 상대가 짧아서 푸시폴드다. 내가 더 깊으면 올인을 다시 하지 않고 콜만 한다.
            else:
                raise_by(stack)
        elif jammer is not None and effective_bb <= RESHOVE_BB:
            # 얕은 스택의 올인(오픈 셔브·리쉬브·림프 셔브)을 받았다: 표 대신 팟 오즈로 받는다(_shove_call)
            if hand in self._range("vs_4bet.raise") or self._shove_call(state, player, jammer, hand):
                state.check_or_call()
            else:
                self._fold_or_check(state)
        elif (raises == 1 and pos == "SB" and s.savvy and effective_bb <= LIMP_JAM_BB and hand in LIMP_JAM
              and any(isinstance(op, CheckingOrCalling) and op.player_index == player for op in state.operations)):
            raise_by(stack)  # 림프 셔브: 림프한 SB가 BB의 아이솔레이션 레이즈에 올인한다
        elif raises == 0:
            if hand in self._range("limpers.raise") and (limpers or pos == "BB"):
                raise_by((open_size(state, self._depth) + limpers) * bb)  # 아이솔레이션
            elif (steal and s.savvy and effective_bb <= LIMP_JAM_BB and hand in LIMP_JAM
                  and self._chance(SB_LIMP_JAM * s.savvy)):
                state.check_or_call()  # 림프 셔브: BB가 아이솔레이션 레이즈하면 올인한다
            elif not limpers and pos != "BB" and (hand in self._range("open", pos) or (
                    self._steal_wide(state, player) and hand in scale(self._range("open", pos), 1 + STEAL_WIDEN * s.savvy))):
                raise_by(open_size(state, self._depth) * bb)
            elif steal and hand in style_range(replace(s, open_scale=max(s.open_scale, BLIND_CALL_FLOOR)), "limp.sb", "",
                                               self.on_bubble, self._depth):
                state.check_or_call()  # 컴플리트: 이미 반을 냈으니 타이트한 성향도 BLIND_CALL_FLOOR보다 덜 좁히지 않는다
            elif hand in self._range("limp.call"):
                if pos != "BB" and self._chance(s.loose_raise):
                    raise_by((open_size(state, self._depth) + limpers) * bb)
                else:
                    state.check_or_call()
            else:
                self._fold_or_check(state)
        elif raises == 1:
            opener = seat_position(state, raisers[0])
            group = vs_open_key(opener, pos)
            squeeze = OPENER_GROUP[opener] if OPENER_GROUP[opener] in ("EP", "MP") else "LATE"
            if callers:  # 콜러가 있으면 3벳은 스퀴즈 레인지로만 한다
                three_bet = scale(self._range("squeeze.raise", squeeze), SQUEEZE_PER_CALLER ** (callers - 1))
                if s.savvy and callers == 1 and squeeze == "LATE":
                    three_bet |= self._range("vs_open.raise", group)  # 뒷자리 오픈은 넓고 콜러는 캡돼 있어 3벳 레인지로 스퀴즈한다
            else:
                three_bet = self._range("vs_open.raise", group)
            posted = sorted(b for b in state.blinds_or_straddles if b)
            # 숙련된 성향의 SB는 콜러가 없으면 3벳 아니면 폴드다(포지션 없이 뒤의 BB까지 두고 플랫하지 않는다). 동전 블라인드는 BB처럼 받는다
            three_bet_or_fold = s.savvy and pos == "SB" and not callers and posted[0] != posted[-1]
            if three_bet_or_fold:
                flats = self._blind_call(state, pos, group, opener, callers) - three_bet
                three_bet = three_bet | scale(flats, SB_FLAT_TO_3BET)
            # 폴라 블러프 3벳: 뒷자리 오픈에 콜러가 없거나 한 명(오픈에 콜한 사람의 레인지는 캡돼 있어 스퀴즈가 잘 통한다)
            polar = (s.savvy and callers <= 1 and OPENER_GROUP[opener] in ("CO", "BTN", "SB")
                     and hand in parse(RANGES["polar"]["bluff"]) and self._chance(POLAR_3BET * s.savvy))
            if s.savvy and effective_bb <= RESHOVE_BB and (
                    hand in three_bet or polar or (not callers and hand in self._range("reshove", squeeze))):
                raise_by(stack)  # 리쉬브·스퀴즈 올인: 얕은 스택에서는 3벳·폴드 대신 바로 올인한다
            elif hand in three_bet or polar:
                # 콜러가 없으면 3배. 큰 3벳에 자주 접는 오프너에게는 모두, 큰 3벳에도 따라오는 오프너에게는 밸류만 크게 친다
                marks = self.tags(self._names[raisers[0]]) if s.savvy and self._names else set()
                big = TAG_FOLD_BIG_3BET in marks or (TAG_CALL_BIG_3BET in marks and hand in THREE_BET_VALUE)
                raise_by(((BIG_3BET_SIZE if big else 3) + callers) * top_bet)
            elif (s.scared and top_bet > SCARED_RAISE * stack) or three_bet_or_fold:
                self._fold_or_check(state)
            elif hand in (self._blind_call(state, pos, group, opener, callers) if pos in ("SB", "BB")
                          else self._position_call(state, player, group, raisers[0], callers)):
                if pos == "BB" and stack <= SHORT_BB * bb and self._chance(s.short_fold):
                    self._fold_or_check(state)
                elif self._chance(s.loose_raise):
                    raise_by((3 + callers) * top_bet)
                else:
                    state.check_or_call()
            else:
                self._fold_or_check(state)
        elif raises == 2:
            # 포스트플랍은 번호 순서로 행동하므로, 3벳한 사람보다 번호가 크면 포지션이 있다(IP).
            side = "IP" if player > raisers[1] else "OOP"
            acted = any(isinstance(op, (CheckingOrCalling, CompletionBettingOrRaisingTo)) and op.player_index == player
                        for op in state.operations)
            if acted:  # 오픈했거나 오픈에 콜했다가 3벳을 받았다
                table = vs_3bet_key(seat_position(state, raisers[0]), side) if raisers[0] == player else side
                four_bet, flat = self._range("vs_3bet.raise", table), self._range("vs_3bet.call", table)
            else:  # 오픈과 3벳을 콜드로 받았다: 콜드 4벳·콜드콜은 아주 좁다
                four_bet, flat = self._range("tree.raise", "cold_4bet"), self._range("tree.call", "cold_4bet")
            if s.savvy and callers and effective_stack(state, player) >= OVERCALL_DEPTH * state.checking_or_calling_amount:
                flat = flat | self._range("overcall.call")  # 3벳에 콜러가 있다: 팟오즈·임플라이드 오즈로 오버콜
            if s.savvy and self._names and TAG_TIGHT in self.tags(self._names[raisers[1]]):
                flat = scale(flat, 1 - TIGHT_RESPECT * s.savvy)  # 타이트한 사람의 3벳은 강하다
            if s.savvy:  # 큰 3벳은 콜 가격이 비싸다. 3벳한 사람의 큰 3벳 성향을 봤으면 반영한다(BIG_3BET 설명)
                ratio = three_bet_ratio(state)
                marks = self.tags(self._names[raisers[1]]) if self._names and ratio >= BIG_3BET else set()
                if TAG_BIG_3BET_BLUFF not in marks:
                    flat = scale(flat, min(1, 1 / ratio))
                if TAG_BIG_3BET_VALUE in marks:
                    flat = scale(flat, 1 - VALUE_RESPECT * s.savvy)
            if hand in four_bet or (s.savvy and raisers[0] == player and not callers and hand in FOUR_BET_BLUFF
                                    and self._four_bet_bluff_ev(state, raisers[1]) > 0):
                raise_by(self._four_bet_to(state))
            elif hand in flat and not (s.scared and top_bet > SCARED_RAISE * stack):
                state.check_or_call()
            elif stack >= DEEP_BB * bb and hand in self._range("limp.call") and self._chance(s.deep_call):
                state.check_or_call()
            else:
                self._fold_or_check(state)
        elif hand in self._range("vs_4bet.raise"):
            raise_by(stack)
        elif hand in self._range("vs_4bet.call") and not (
                s.savvy and stack >= JAM_4BET_BB * bb and any(state.statuses[i] and not state.stacks[i] for i in raisers)):
            state.check_or_call()  # 숙련된 성향은 깊은 스택의 4벳 올인을 콜 범위(JJ·AQs)로 받지 않는다(올릴 범위 QQ+·AK만)
        else:
            self._fold_or_check(state)

    def _postflop(self, state: State) -> None:
        s = self.playing
        player = state.actor_index
        street = state.street_index
        strength = made_strength(state, player)
        hole = [repr(c)[0] for c in state.hole_cards[player]]
        board = [repr(c)[0] for c in state.get_board_cards(0)]
        if s.ace_magnet and strength == 1 and "A" in hole and ("A" in board or hole == ["A", "A"]):
            strength = 2
        outs = draw_outs(state, player)
        cards = [repr(c) for c in state.get_board_cards(0)]
        opponents = sum(1 for i, status in enumerate(state.statuses) if status and i != player)
        if street == 2 and outs >= 8:
            self._drew = True
        raiser = preflop_raiser(state)
        actions = street_actions(state)
        bettors = [p for p, bet in actions if bet]
        mine = [k for k, (p, _) in enumerate(actions) if p == player]
        checked = bool(mine) and not any(bet for _, bet in actions[:mine[0]])  # 이번 스트리트에 먼저 체크했다
        bluff, call_down, semi_bluff = s.bluff, s.call_down, s.semi_bluff
        if street == 1 and raiser == player and s.cbet is not None:
            bluff = s.cbet  # C벳
        if street == 1 and bettors == [raiser] and raiser != player and s.vs_cbet is not None:
            call_down = s.vs_cbet  # C벳을 받았다
        if street > s.bluff_streets:
            bluff = semi_bluff = 0
        if street == 3 and s.river_call_down is not None:
            call_down = s.river_call_down
        if s.scared and state.total_pot_amount > SCARED_POT * state.stacks[player]:
            strength -= 1
            bluff = call_down = semi_bluff = 0
        if s.savvy and opponents > 1:  # 멀티웨이에서는 블러프를 줄인다
            bluff *= MULTIWAY_BLUFF ** (opponents - 1)
            semi_bluff *= MULTIWAY_BLUFF ** (opponents - 1)
        # 헤즈업이면 관찰한 상대의 태그로 노린다: 과폴드에게는 블러프를 늘리고, 콜링 스테이션에게는 블러프를 접고 얇게 밸류 벳한다.
        # 체크레이즈 많은 상대에게는 블러프를 줄인다(체크 레인지에 강한 패가 있다)
        rival = next((i for i, status in enumerate(state.statuses) if status and i != player), None)
        caller_nuts = False  # 콜러가 넛 어드밴티지를 가졌다(RANGE_EDGE 설명)
        if (s.savvy and street == 1 and raiser == player and opponents == 1 and state.checking_or_calling_amount == 0
                and _preflop_actions(state)[:2] == (1, 0) and seat_position(state, player) in RANGES["open"]):
            range_edge, nut_edge = flop_edges(seat_position(state, player), seat_position(state, rival), tuple(cards))
            if range_edge >= RANGE_EDGE:
                bluff = min(1, bluff * (1 + RANGE_CBET * s.savvy))
            caller_nuts = nut_edge <= -NUT_EDGE
            if caller_nuts:
                bluff *= 1 - RANGE_CBET * s.savvy
        marks = self.tags(self._names[rival]) if s.savvy and opponents == 1 and self._names else set()
        if TAG_OVERFOLD in marks:
            bluff = max(bluff, OVERFOLD_BLUFF * s.savvy)
        if TAG_CHECK_RAISER in marks:
            bluff *= 1 - TRAP_RESPECT * s.savvy
        no_bluff = TAG_STATION in marks and self._chance(STATION_BLUFF_CUT * s.savvy)
        if no_bluff:
            bluff = semi_bluff = 0
        to_call = state.checking_or_calling_amount
        trapping = strength >= s.trap and street < 3

        hole_values = {RANK_ORDER.index(repr(c)[0]) for c in state.hole_cards[player]}
        top_pair = strength == 1 and max(RANK_ORDER.index(c[0]) for c in cards) in hole_values
        overpair = strength == 1 and len(hole_values) == 1 and min(hole_values) > max(RANK_ORDER.index(c[0]) for c in cards)
        if to_call == 0:
            donk_spot = raiser not in (None, player) and raiser in state.actor_indices
            # 약한 페어(세컨드 페어 이하·언더페어): 턴·리버에서 벳하면 더 나쁜 패는 접고 더 좋은 패만 받으니 쇼다운 가치로 체크한다
            weak_pair = (s.savvy and street >= 2 and strength == 1 and not top_pair and not overpair and outs < 8
                         and TAG_STATION not in marks)
            dry_trap = s.savvy and street == 1 and opponents == 1 and dry_flop(cards) and (
                (top_pair and self._chance(DRY_TRAP * s.savvy)) or (strength >= 3 and self._chance(SET_TRAP * s.savvy)))
            if donk_spot and self._chance(s.donk):
                value = strength >= s.bet_strength
                bet = self._bet(state, street, strength >= 3)
                self._raise_to(state, bet if value else self._bluff_bet(state, bet))
            elif trapping or dry_trap:
                state.check_or_call()  # 마른 플랍의 트랩: 탑페어는 팟 조절, 트립스 이상은 체크레이즈·턴을 노린다
            elif s.savvy and previous_aggressor(state) not in (None, player) and previous_aggressor(state) in state.actor_indices:
                state.check_or_call()  # 공격자에게 체크한다(동크 벳은 약한 플레이어의 습관). 강한 패는 벳이 오면 체크레이즈한다
            elif s.savvy and street == 3 and self._turn_xr and opponents == 1:
                # 턴 체크레이즈 뒤 리버: 투페어 이상과 놓친 드로우만 팟 크기로 건다(XR_BLUFF 설명)
                if strength >= 2 or (strength == 0 and not no_bluff and self._chance(XR_BARREL * s.savvy)):
                    self._raise_to(state, state.total_pot_amount * XR_RIVER_BET)
                else:
                    state.check_or_call()
            elif weak_pair:
                state.check_or_call()
            # 숙련된 성향은 약한 페어로 체크레이즈를 노리지 않는다(탑페어·오버페어·투페어 이상)
            elif ((top_pair or overpair or strength >= 2) if s.savvy else strength >= 1) and self._chance(s.check_raise):
                self._check_raise = (id(state), street)
                state.check_or_call()
            elif strength >= s.bet_strength or (strength == s.bet_strength - 1 >= 1 and self._chance(s.thin_value)):
                self._raise_to(state, self._bet(state, street, strength >= 3, caller_nuts))
            elif (self.rng.random() < bluff or (outs >= 8 and self._chance(semi_bluff))
                  or (not no_bluff and self._savvy_bluff(street, strength, outs, semi_bluff, opponents, cards))):
                self._raise_to(state, self._bluff_bet(state, self._bet(state, street, True, caller_nuts)))
            else:
                state.check_or_call()
            return

        pot_odds = to_call / (state.total_pot_amount + to_call)
        # 맞을 확률은 남은 카드 장수로 근사한다: 플랍에서는 턴·리버 두 장을 본다고 보고 아웃 × 4%, 턴에서는 아웃 × 2%.
        # (예전엔 플랍도 한 장만 셌더니 플러시 드로우가 1/3 팟 벳에도 접어 수딧·커넥터의 실현율이 낮게 나왔다)
        all_in = to_call >= state.stacks[player]
        equity = outs * (4 if street == 1 else 2) / 100
        draw_ok = equity >= pot_odds or (s.chase and outs > 0)
        # 체크레이즈는 한 번만 한다. 그 뒤 다시 레이즈를 받으면 아래 '내 베팅이 레이즈를 받았다'를 따른다.
        check_raising = self._check_raise == (id(state), street) and strength >= 1 and player not in bettors
        cheap = strength >= s.call_strength and pot_odds <= CHEAP_CALL
        # 동크 베팅: 프리플랍 레이저인 내가 이번 스트리트에서 행동하기 전에 나온 첫 베팅(뒤에 레이즈가 없을 때)
        donked = raiser == player and len(bettors) == 1 and all(p != player for p, _ in actions)
        start = state.starting_stacks[player]
        sunk = start - state.stacks[player] >= SUNK_SHARE * start

        bet_share = to_call / (state.total_pot_amount - to_call)  # 받은 벳이 벳 전 팟의 몇 배인가
        # 숙련된 성향의 MDF 방어: 작은 플랍 벳에 플로트, 플랍 레이즈에는 탑페어 이상·드로우로 버틴다, 큰 리버 벳에는 약한 페어를 접는다
        floating = (s.savvy and street == 1 and len(bettors) == 1 and strength == 0 and bet_share <= 0.5
                    and float_hand(hole, [repr(c) for c in state.hole_cards[player]], cards)
                    and self._chance(FLOAT * s.savvy * (1 - call_down)))  # call_down으로 이미 따라가는 성향(균형형)은 덜 더한다
        # 내 벳이 처음 레이즈를 받았을 때만(재레이즈·턴·리버 레이즈는 밸류 위주라 좁게 받는다). vs_raise를 정한 성향(유리대포)은 그대로 접는다
        hold_vs_raise = (s.savvy and street == 1 and len(bettors) == 2 and s.vs_raise is None
                         and (top_pair or overpair or outs >= 8) and TAG_CHECK_RAISER not in marks)
        # 리버 벳: 블러퍼(폴라 사이즈의 오버벳 포함)에게는 페어로 받고, 정직한 사람의 큰 벳에는 탑페어도 접는다.
        # 턴·리버의 큰 벳에는 약한 페어를 접는다(턴은 call_down 확률로 버틴다)
        catch = s.savvy and street == 3 and strength >= 1 and (
            TAG_BLUFFER in marks or (TAG_POLAR in marks and bet_share >= 1))
        weak_late = (s.savvy and street >= 2 and strength == 1 and not overpair and bet_share >= WEAK_FOLD_BET
                     and (not top_pair or (street == 3 and TAG_HONEST in marks)) and not catch
                     and (s.river_call_down is None if street == 3 else not self._chance(call_down)))

        def fold_or_sunk_call():  # 많이 넣은 판은 아까워서 따라간다
            if sunk and self._chance(s.sunk_cost):
                state.check_or_call()
            else:
                state.fold()
        if trapping:
            state.check_or_call()
        elif check_raising:
            self._raise_to(state, max(state.bets) * 3)
        elif player in bettors:
            # 내 베팅이 레이즈(체크레이즈 포함)를 받았다. 더 강한 패만 따라가고 아주 강하면 다시 레이즈한다.
            need = s.vs_raise if s.vs_raise is not None else s.call_strength + 1
            if strength > need:
                self._raise_to(state, max(state.bets) * 3)
            elif strength >= need or draw_ok or cheap or hold_vs_raise:
                state.check_or_call()
            else:
                fold_or_sunk_call()
        elif (donked and strength >= 1 and self._chance(s.raise_donk)
              and not (s.savvy and strength == 1 and (street == 3 or not (top_pair or overpair)))):
            # 숙련된 성향은 약한 페어(카운터핏 포함)로 올리지 않고, 리버에서는 원페어로 올리지 않는다(더 좋은 패만 콜한다)
            self._raise_to(state, max(state.bets) * 3)  # 프리플랍 레이저로 동크 베팅을 받았다
        elif strength > s.bet_strength:
            self._raise_to(state, max(state.bets) * 3)
        elif s.savvy and street < 3 and outs >= 8 and not all_in and self._chance(SEMI_RAISE * semi_bluff):
            self._raise_to(state, max(state.bets) * 3)  # 드로우로 세미블러프 레이즈(먼저 체크했으면 체크레이즈)
        elif (s.savvy and street == 2 and checked and opponents == 1 and len(bettors) == 1 and 4 <= outs < 8
              and not all_in and not no_bluff and self._chance(XR_BLUFF * semi_bluff)):
            self._raise_to(state, max(state.bets) * 3)  # 거트샷으로 턴 체크레이즈 블러프
        elif weak_late and not draw_ok:
            fold_or_sunk_call()
        elif strength >= s.call_strength or draw_ok or floating or catch or self.rng.random() < call_down:
            if pot_odds <= CRY_ODDS and strength <= s.call_strength and self._chance(s.no_commit):
                state.fold()  # 싸게 따라갈 수 있는데 패가 약해 보여 접는다
            else:
                state.check_or_call()
        else:
            fold_or_sunk_call()
        if street == 2 and checked and isinstance(state.operations[-1], CompletionBettingOrRaisingTo):
            self._turn_xr = True
