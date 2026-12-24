"""스팟 문제(/quiz): 무작위 스팟을 만들고, 레인지 표 모델의 전략으로 정답·설명 보기·해설을 만든다.

스팟은 인원·시작 스택을 고르고, 앞사람들은 자기 레인지에서 핸드를 뽑아 모델 빈도대로 행동하며 진행한다.
포스트플랍 문제면 보드를 무작위로 깔고 같은 방식으로 진행한다. 문제를 낼 자리에 오면 그 자리의 레인지에서
내 핸드를 뽑는다(늘 폴드하는 핸드만 나오지 않게 플레이하는 핸드를 더 자주 뽑는다).

채점: 빈도가 가장 높은 액션이 정답, 빈도가 MIXED 이상인 다른 액션은 허용, 나머지는 오답이다.
설명 보기(체크박스)는 이 스팟·핸드에 대해 참인 것과 거짓인 것을 섞어 몇 개만 낸다.
결과는 사용자가 저장을 누를 때만 records/quiz/<시각>.json에 남긴다(개인 기록이라 git에 올리지 않는다).

이어 풀기: 문제를 푼 뒤 그 핸드를 내가 고른 액션(사이즈 포함)대로 이어 가며 리버까지 내 결정마다 문제를 낸다.
상대는 모델 빈도대로 행동한다. 상태(덱·줄·보드·내 핸드)는 페이지가 들고 있다가 결정마다 다시 보낸다.
"""

import json
import math
import random
import re
from datetime import datetime
from pathlib import Path
from urllib.parse import urlencode

from analysis import tuning
from analysis.leaks import DRILLS, drill_weights, load
from bots.ranges import ORDER, combos
from simulations.board import CATEGORIES, DECK, category, combo_class, combos_of, texture
from simulations.icm import payouts as game_payouts
from simulations.postflop import NO_LEAN
from simulations.range_table import BRANDS, range_view

QUIZ = Path("records") / "quiz"
SIZES = [6, 9]
STARTS = [30, 50, 100]  # 평균 스택(BB)
SPREAD = (0.3, 2.0)  # 자리마다 평균 스택에 곱하는 배율의 범위(숏·커버 스택이 섞이게)
MIN_STACK = 5
SHORT_STACKS = (2, 10)  # 푸시폴드 연습: 이 테이블 모든 자리의 스택 범위(BB)
# 토너먼트 구간: 키 → (이름, 평균 스택 범위(BB), ICM 비중). 레지마감 전은 리엔트리할 수 있어 칩 EV와 섞는다(비중이 낮다)
PHASES = {
    "early": ("게임 초기", (80, 120), 0.25),
    "mid": ("게임 중반", (40, 70), 0.35),
    "late_reg": ("레지마감 직전", (25, 45), 0.6),
    "closed": ("레지마감 구간", (20, 40), 1.0),
    "near": ("버블 근처", (15, 35), 1.0),
    "hard": ("하드 버블", (12, 30), 1.0),
    "stone": ("스톤 버블", (12, 30), 1.0),
    "money": ("머니인 이후 머니점프", (15, 40), 1.0),
}
STORE_GAMES = ["daily", "double_daily", "daily_satellite"]  # 하이롤러 새틀라이트는 상금 순서가 이상해(1등 2 < 2등 6) 뺀다
MTT_ENTRIES = (40, 90)
MTT_PAID = 0.15  # 일반 MTT: 상위 15%에게 지급
MIN_CASH = 1.5  # 일반 MTT 최소 상금(바이인 배수). 나머지 상금은 1/등수 비율로 나눈다
POSTFLOP_SHARE = 0.5  # 포스트플랍 문제의 비율
STOP = {False: 0.5, True: 0.5}  # 내 결정마다 여기서 문제를 낼 확률(프리플랍, 포스트플랍). 아니면 모델 빈도로 진행한다
TAGS = {"UNKNOWN": 0.4, "REC": 0.3, "REG": 0.3}  # 상대 자리마다 붙이는 태그(range_table의 읽음 그룹)와 비율. 나는 기준(균형)
FOLLOW_TRIES = 6  # 이어 풀기: 내 액션에 모두 폴드해 프리플랍에서 끝나면 상대 응답을 이만큼 다시 굴려 누군가 따라오게 한다(연습용)
FOLD_WEIGHT = 0.15  # 내 핸드를 뽑을 때 늘 폴드하는 핸드의 가중치(플레이하는 핸드는 1)
SIZE_CLOSE = 0.1  # 레인지 평균 EV가 추천 크기와 이 비율 안이면 '괜찮은 크기'(모델이 정밀하지 않아 한 크기만 정답으로 보지 않는다)
MIXED = 0.05  # 이 빈도 이상이면 허용
SET_MINE = 0.05  # 셋 마이닝: 콜 금액이 유효 스택의 이 비율 미만일 때만 보기로 낸다(셋이 맞으면 크게 받을 스택이 남아 있을 때)
RANGE_BET = 75  # 레인지의 이 %(콤보) 이상이 벳하면 레인지 벳
LEAK_SHARE = tuning.QUIZ_SHARE  # 누수 연습: 이 비율의 문제는 내 누수 스팟에서, 누수별 실수 수에 비례해 고른다(나머지는 무작위)
# 누수 연습에서 내 자리: 그 스팟이 가장 자주 생기는 자리(없으면 무작위). 3벳을 받는 오프너는 어느 자리든 된다
DRILL_HERO = {"sb_open": "SB", "facing_bet": "BB", "lead": "BB", "river_bluff": "BTN"}
DRILL_TRIES = 4  # 턴·리버 누수 연습은 판이 끝나지 않게 폴드를 이 배수만큼 더 다시 굴린다(포스트플랍 계산이 느려 다시 진행하는 것보다 싸다)
LEAK_GAMES = tuning.GAMES  # 반영한 값이 없을 때 최근 이만큼의 게임 기록으로 센다
RECORDS = Path("records")
TEXTURES = ["레인보우", "투톤 (플러시 드로우)", "모노톤", "페어드", "연결됨 (스트레이트 가능)",
            "반쯤 연결 (스트레이트 드로우)", "끊김", "웻", "드라이"]


def query(base: dict, line: list, board: list, post: list, hold: tuple | None = None) -> str:
    items = [(k, v) for k, v in base.items() if k not in ("stacks", "info", "hero", "reads")]
    items += [("stack", f"{n}:{v}") for n, v in base.get("stacks", {}).items()]
    items += [("lock", f"{n}:{r}") for n, r in base.get("reads", {}).items()]
    items.append(("line", ",".join(line)))
    if board:
        items.append(("board", ",".join(board)))
    if post:
        items.append(("post", ",".join(post)))
    if hold:
        items.append(("hold", f"{hold[0]}:{hold[1]}"))
    return urlencode(items)


def draw(rng: random.Random, weights: dict) -> str | None:
    """핸드 → 가중치(콤보 수를 곱해) 비율로 하나 뽑는다."""
    items = [(h, w * combos(h)) for h, w in weights.items() if w > 0]
    total = sum(w for _, w in items)
    x = rng.random() * total
    for h, w in items:
        x -= w
        if x <= 0:
            return h
    return items[-1][0] if items else None


def own_range(data: dict) -> dict:
    return data["ranges"][data["actor"]] if data.get("street") else data["actor_range"]


def act(rng: random.Random, data: dict, hand: str) -> str:
    """hand를 든 차례인 자리가 모델 빈도대로 고른 액션 토큰."""
    f = data["strategy"].get(hand, {"raise": 0.0, "call": 0.0})
    tokens = {o["token"] for o in data["options"]}
    x = rng.random()
    if x < f["raise"]:
        if data.get("street"):
            return data.get("view") or "a"
        return "r" if "r" in tokens and rng.random() >= f.get("jam", 0) else "a"  # jam: 공격 중 올인 비율(셔브 구간의 오픈)
    if x < f["raise"] + f["call"] or "f" not in tokens:
        return "c" if "c" in tokens else "x"
    return "f"


def mtt_payouts(entries: int) -> list[float]:
    """일반 MTT 상금(바이인 배수, 상금 총액 = 엔트리 수): 모두 MIN_CASH를 받고, 나머지를 1/등수 비율로 나눈다."""
    paid = max(2, round(entries * MTT_PAID))
    rest = entries - paid * MIN_CASH
    weights = [1 / k for k in range(1, paid + 1)]
    return [round(MIN_CASH + rest * w / sum(weights), 2) for w in weights]


def structure(rng: random.Random) -> tuple[str, int, list[float]]:
    """(이름, 엔트리 수, 등수별 상금): 헤즈업 매장 게임(2명 지급) 또는 일반 MTT."""
    if rng.random() < 0.5:
        key = rng.choice(STORE_GAMES)
        game = BRANDS["headsup"]["games"][key]
        least = min(r["entries"] for r in game["payouts"] if len(r["places"]) == 2)  # 2명 지급부터(1명이면 버블이 없다)
        entries = rng.randint(least, least + 12)
        return f"헤즈업 {game['name']}", entries, game_payouts(game, entries)
    entries = rng.randint(*MTT_ENTRIES)
    return "일반 MTT", entries, mtt_payouts(entries)


def players_left(rng: random.Random, phase: str, entries: int, paid: int) -> int:
    """구간에 맞는 남은 인원. 버블 근처는 지급 인원의 10~20%(적어도 4명) 남음, 하드 2~3명, 스톤 1명."""
    near_hi = paid + max(4, math.ceil(paid * 0.2))
    return {
        "early": max(near_hi + 1, round(entries * rng.uniform(0.9, 1.0))),
        "mid": max(near_hi + 1, round(entries * rng.uniform(0.6, 0.8))),
        "late_reg": max(near_hi + 1, round(entries * rng.uniform(0.45, 0.6))),
        "closed": rng.randint(near_hi + 1, max(near_hi + 1, round(entries * 0.45))),
        "near": rng.randint(paid + max(4, math.ceil(paid * 0.1)), near_hi),
        "hard": paid + rng.randint(2, 3),
        "stone": paid + 1,
        "money": rng.randint(2, paid),
    }[phase]


def make_base(rng: random.Random, short: bool = False, hero: str | None = None) -> dict:
    """토너먼트 구간·상금 구조를 정하고, 남은 인원에 맞춰 이 테이블과 다른 테이블의 스택을 흩뿌린다.
    내 자리(hero, 없으면 무작위)를 정하고 다른 자리마다 태그(TAGS)를 붙인다. 문제는 내 자리 차례에서만 낸다.

    short면 이 테이블의 모든 스택을 SHORT_STACKS 안에 둬 푸시폴드 구간 문제만 나오게 한다.
    """
    name, entries, pay = structure(rng)
    phases = [k for k in PHASES if k != "money" or len(pay) > 2]  # 머니점프는 지급 단계가 여럿일 때(일반 MTT)
    phase = rng.choice(phases)
    label, (low, high), weight = PHASES[phase]
    left = players_left(rng, phase, entries, len(pay))
    avg = rng.randint(low, high)
    stack = lambda: max(MIN_STACK, round(avg * rng.uniform(*SPREAD)))
    if short:
        avg = sum(SHORT_STACKS) // 2
        stack = lambda: rng.randint(*SHORT_STACKS)
    base = {"size": min(rng.choice(SIZES), left), "start": avg, "payouts": ",".join(map(str, pay)), "icm_w": weight}
    names = [s["name"] for s in range_view(query(base, [], [], []))["seats"]]
    base["stacks"] = {n: stack() for n in names}
    base["hero"] = hero if hero in names else rng.choice(names)
    base["reads"] = {n: rng.choices(list(TAGS), list(TAGS.values()))[0] for n in names if n != base["hero"]}
    others = [stack() for _ in range(left - len(names))]
    if others:
        base["field"] = ",".join(map(str, others))
    base["info"] = {"phase": label, "structure": name, "entries": entries, "left": left, "paid": len(pay), "payouts": pay, "avg": avg,
                    "to_money": max(0, left - len(pay)), "weight": weight}
    return base


def aggressive(token: str) -> bool:
    return token[0] in "rba"  # 레이즈·벳·올인


def drill_spot(key: str, data: dict) -> bool:
    """차례인 자리의 결정이 누수 스팟 key(DRILLS)인가."""
    actor, tokens = data["actor"], {o["token"] for o in data["options"]}
    raises = [h for h in data["history"] if aggressive(h["token"])]
    if key == "sb_open":  # 콜러 없이 오픈 하나를 받은 SB
        return not data.get("street") and actor == "SB" and len(raises) == 1 and raises[0]["token"] == "r" \
            and not any(h["token"] == "c" for h in data["history"])
    if key == "vs_3bet":  # 내 오픈이 3벳을 받았다
        return not data.get("street") and len(raises) == 2 and raises[0]["seat"] == actor
    if key == "facing_bet":
        return bool(data.get("street")) and "f" in tokens
    if key == "river_bluff":  # 리버에서 벳을 받지 않았고, 포스트플랍에서 내 벳·레이즈를 누가 콜했다
        return data.get("street") == "리버" and "f" not in tokens and called_after(data, actor)
    # lead: 턴·리버에서 공격자가 아닌 내가 먼저 행동한다(벳을 받지 않았다)
    return data.get("street") in ("턴", "리버") and "f" not in tokens and street_opener(data) \
        and last_aggressor(data) not in (None, actor)


def called_after(data: dict, seat: str) -> bool:
    """포스트플랍에서 seat의 벳·레이즈를 다른 자리가 콜했는가."""
    last = None
    for h in data.get("post_history", []):
        if aggressive(h["token"]):
            last = h["seat"]
        elif h["token"] == "c" and last == seat and h["seat"] != seat:
            return True
    return False


def last_aggressor(data: dict) -> str | None:
    moves = data["history"] + data.get("post_history", [])
    return next((h["seat"] for h in reversed(moves) if aggressive(h["token"])), None)


def street_opener(data: dict) -> bool:
    """포스트플랍에서 이 스트리트의 첫 행동인가."""
    return bool(data.get("street")) and not any(h["street"] == data["street"] for h in data.get("post_history", []))


_weights: dict = {}


def leak_weights(folder: Path | None = None) -> dict[str, float]:
    """누수별 실수 수. 게임 끝에 반영한 값(analysis.tuning)이 있으면 그것을, 없으면 최근 LEAK_GAMES개 게임 기록에서 센다
    (analysis.leaks.drill_weights, 기록이 바뀔 때만 다시 센다)."""
    if folder is None and (approved := tuning.load().get("quiz")) is not None:
        return approved
    paths = sorted((folder or RECORDS).glob("*.phhs"), key=lambda p: p.stat().st_mtime)[-LEAK_GAMES:]
    key = tuple((p, p.stat().st_mtime) for p in paths)
    if key not in _weights:
        _weights.clear()
        _weights[key] = drill_weights(load(paths)) if paths else {}
    return _weights[key]


def walk(rng: random.Random, postflop: bool, base: dict, want: str | None = None) -> dict | None:
    """base(구간·스택)에서 무작위 스팟 하나. want(DRILLS 키)면 그 누수 스팟에서만 문제를 낸다.
    문제를 낼 자리에 닿지 못하면(모두 폴드 등) None."""
    deck = DECK[:]
    rng.shuffle(deck)
    line, board, post = [], [], []
    for _ in range(60):
        data = range_view(query(base, line, board, post))
        if data["actor"] is None:
            if not postflop or not data.get("need"):
                return None
            if want == "lead" and len(board) < 4 and last_aggressor(data) == next(
                    (x["name"] for x in data["seats"] if not x["folded"] and not x["allin"]), None):  # 다음 스트리트 첫 행동
                return None  # 공격자가 먼저 행동하면 리드 스팟이 거의 안 나온다(포스트플랍 계산이 느려 일찍 다시 굴린다). 맞는지는 drill_spot이 본다
            board += [deck.pop() for _ in range(3 if not board else 1)]  # 다음 스트리트 카드
            continue
        mine = data["actor"] == base["hero"]
        if mine and postflop == bool(data.get("street")) and (drill_spot(want, data) if want else rng.random() < STOP[postflop]):
            spot = hero_spot(rng, base, line, board, post, data)
            hole = (spot["combo"][:2], spot["combo"][2:])
            # 이어 풀기 상태: 남은 덱(보드에 내 카드가 안 나오게 뺀다)과 지금까지의 줄
            return dict(spot, state={"base": base, "deck": [c for c in deck if c not in hole], "line": line, "board": board,
                                     "post": post, "hero": spot["hero"], "combo": spot["combo"]})
        token = act(rng, data, draw(rng, own_range(data)))
        ends = mine or sum(not x["folded"] for x in data["seats"]) == 2  # 이 폴드로 판이 끝난다(내가 접어도 문제를 낼 수 없다)
        tries = FOLLOW_TRIES * (DRILL_TRIES if want in ("lead", "river_bluff") else 1)
        reroll = postflop and (not data.get("street") or want in ("lead", "river_bluff")) and ends or want == "vs_3bet" and mine
        for _ in range(tries if reroll else 0):  # 3벳을 받는 연습은 내가 오픈해야 한다
            # 포스트플랍 문제를 만들 때는 프리플랍(턴·리버 누수 연습이면 플랍·턴도)에서 판이 끝나지 않게 다시 굴린다(핸드 이어 풀기와 같은 연습용 보정)
            if token != "f":
                break
            token = act(rng, data, draw(rng, own_range(data)))
        if mine and token == "f":
            return None
        (post if data.get("street") else line).append(token)
    return None


def hero_spot(rng, base, line, board, post, data, combo: str | None = None) -> dict:
    """data의 차례인 자리에 내 핸드(없으면 그 자리 레인지에서 뽑는다)를 주고 문제·정답·보기를 만든다."""
    actor = data["actor"]
    if combo is None:
        # 플레이 빈도(레이즈+콜)에 비례해 뽑고, 늘 폴드하는 핸드는 FOLD_WEIGHT만큼
        weights = {h: w * max(f["raise"] + f["call"] if (f := data["strategy"].get(h)) else 0.0, FOLD_WEIGHT)
                   for h, w in own_range(data).items()}
        hand = draw(rng, weights)
        combo = "".join(rng.choice(combos_of(hand, set(board))))
    # 포스트플랍은 레인지 전체가 쓰는 크기(레인지 표와 같은 크기)에서 내 핸드의 빈도를 본다
    q = query(base, line, board, post, (actor, combo)) + (f"&view={data['view']}" if data.get("view") else "")
    final = range_view(q)
    cls = combo_class(combo)
    return {"query": q, "hero": actor, "combo": combo, "class": cls, "context": base["info"],
            "board": board, **view_of(final), **answer_of(rng, final, cls, combo, board, data)}


def view_of(data: dict) -> dict:
    """문제 화면에 보일 것(정답은 빼고)."""
    return {
        "size": len(data["seats"]), "start": data["start"], "pot": data["pot"], "street": data.get("street") or "프리플랍",
        "effective": data.get("effective"), "depth_label": data.get("depth_label"), "spot": data.get("spot") or data.get("end", ""),  # 핸드가 끝난 노드엔 spot 대신 end(끝난 사유)
        "seats": [{k: s[k] for k in ("name", "seat", "stack", "left", "bet", "folded", "allin", "button", "read", "label")} for s in data["seats"]],
        # 액션 트리(레인지 표처럼 칩으로 그린다): 자리·표시·토큰(폴드·레이즈 색), 포스트플랍은 스트리트도
        "history": [{k: h[k] for k in ("seat", "label", "token")} for h in data["history"]],
        "post_history": [{k: h[k] for k in ("seat", "label", "token", "street")} for h in data.get("post_history", [])],
    }


def kind_of(token: str) -> str:
    return "fold" if token == "f" else "passive" if token in ("c", "x") else "aggr"


def answer_of(rng: random.Random, data: dict, cls: str, combo: str, board: list, open_data: dict) -> dict:
    """정답 빈도·추천 크기·설명 보기·해설. open_data는 내 핸드를 정하기 전의 같은 스팟(레인지 표에 쓴다)."""
    tokens = {o["token"] for o in data["options"]}
    f = data["strategy"].get(cls, {"raise": 0.0, "call": 0.0, "bluff": False})

    def freq_of(raise_, call):
        out = {"aggr": raise_, "passive": call, "fold": max(0.0, 1 - raise_ - call)}
        if "f" not in tokens:  # 체크할 수 있으면 폴드는 없다
            out["passive"] += out.pop("fold")
        return {k: round(v, 2) for k, v in out.items()}
    freq = freq_of(f["raise"], f["call"])
    choices = [{"token": o["token"], "key": kind_of(o["token"]), "label": o["label"]} for o in data["options"]]
    best = max(freq, key=freq.get)
    # 레인지 모양·벳 비율은 레인지 전체(open_data) 기준이다. data는 내 핸드 하나만 넣고 계산한 것이라 모양이 없다
    shown = pick_statements(rng, statements(open_data, cls, combo, board, best, f))
    sizes = open_data.get("bet_sizes") or []  # 크기는 레인지 전체 기준(핸드 하나로 고르면 레인지마다 크기가 갈린다)
    # 추천 크기: 포스트플랍은 레인지 평균 EV가 가장 큰 크기(★, 벳하는 핸드가 있을 때), 프리플랍은 모델의 레이즈 크기
    recommended = next((z["label"] for z in sizes if z["best"]), None) if data.get("street") else data["raise_label"]
    if data.get("street"):
        size_token = next((z["token"] for z in sizes if z["best"]), None)
    else:
        size_token = "a" if "올인" in (data["raise_label"] or "") or "r" not in tokens or f.get("jam", 0) > 0.5 else "r"
        recommended = next((o["label"] for o in data["options"] if o["token"] == size_token), recommended)
    ev = data.get("post_ev", {}).get(cls) if data.get("street") else data.get("ev", {}).get(cls)
    top = next((z["ev"] for z in sizes if z["token"] == size_token), None) if data.get("street") else None
    close = [z["token"] for z in sizes if top is not None and "추천 제외" not in z["label"]
             and z["token"] != size_token and z["ev"] >= top - SIZE_CLOSE * abs(top)]
    return {
        "choices": choices,
        "statements": [{"group": g, "text": t, "truth": ok} for g, t, ok in shown],
        "answer": {"freq": freq, "best": best, "size": recommended,
                   # 크기마다 내 핸드의 빈도(포스트플랍): 추천과 다른 크기로 벳·레이즈하면 그 크기의 빈도로 채점한다
                   "size_freq": {t: freq_of(*st[cls]) for t, st in data.get("size_strategy", {}).items() if cls in st},
                   "size_token": size_token, "size_close": close, "size_ev": {z["token"]: z["ev"] for z in sizes},  # 사이즈별 레인지 평균 EV(포스트플랍)
                   "effective": data.get("effective"),
                   "shape": open_data.get("shape", ""), "raise_pct": open_data.get("raise_pct"), "call_pct": open_data.get("call_pct"),
                   "ev": ev, "notes": data.get("notes", []),
                   # 해설의 레인지 표: 이 자리가 지금 들고 있을 핸드마다 [공격, 수동 빈도, 블러프인가] (13×13 순서는 grid)
                   "grid": open_data["grid"], "jam": open_data.get("raise_jam", False),  # 차트의 공격이 올인이면 진한 색
                   "chart": {h: [round(st["raise"], 2), round(st["call"], 2), bool(st.get("bluff"))]
                             for h, w in own_range(open_data).items() if w > 0.001
                             for st in [open_data["strategy"].get(h, {"raise": 0.0, "call": 0.0})]},  # 전략에 없으면 폴드
                   "texture": texture(board) if board else [],
                   "advantage": open_data.get("advantage") if board else None,
                   "category": CATEGORIES[category([combo[:2], combo[2:]], board)] if board else None},
    }


GROUPS = ["벳·레이즈 이유", "콜·체크 이유", "폴드 이유", "레인지·핸드·보드"]  # 폴드 이유는 벳·레이즈를 받을 때만


def pick_statements(rng: random.Random, tags: list[tuple[str, str, bool]]) -> list[tuple[str, str, bool]]:
    """묶음마다 참 0~2개와 거짓 1~2개를 섞어 고른다. 전체에 참과 거짓이 하나씩은 있게 한다(묶음 순서는 그대로)."""
    shown = []
    for group in GROUPS:
        trues = [t for t in tags if t[0] == group and t[2]]
        falses = [t for t in tags if t[0] == group and not t[2]]
        part = rng.sample(trues, min(len(trues), rng.choice([0, 1, 1, 2]))) + rng.sample(falses, min(len(falses), rng.choice([1, 2])))
        rng.shuffle(part)
        shown += part
    for want in (True, False):  # 참(또는 거짓)이 하나도 없으면 아무 묶음에서 하나 더한다
        if not any(t[2] == want for t in shown):
            extra = [t for t in tags if t[2] == want and t not in shown]
            if extra:
                shown.append(rng.choice(extra))
    return sorted(shown, key=lambda t: GROUPS.index(t[0]))


def statements(data: dict, cls: str, combo: str, board: list, best: str, f: dict) -> list[tuple[str, str, bool]]:
    """(묶음, 설명, 참인가). 벳·레이즈 이유, 콜·체크 이유, 폴드 이유(받을 때), 레인지·핸드·보드."""
    post = bool(data.get("street"))
    attack, passive, fold = best == "aggr", best == "passive", best == "fold"
    facing = any(o["token"] == "f" for o in data["options"])  # 폴드가 있으면 벳·레이즈를 받고 있다(아니면 체크할 수 있다)
    cat = category([combo[:2], combo[2:]], board) if board else None
    shape = data.get("shape", "")
    aggr_shape = shape.split(" · ")[0] if shape and not shape.startswith(("콜", "체크")) else ""
    passive_shape = next((part for part in shape.split(" · ") if part.startswith(("콜", "체크"))), "")
    word = "벳" if post else "레이즈"
    bet, why, out, info = GROUPS
    # ICM이 무거운가: 포스트플랍 리스크 프리미엄 ×1.3 이상, 프리플랍 올인 콜 배율 ×0.8 이하
    icm = [float(m.group(2)) for n in data.get("notes", []) if (m := re.search(r"(리스크 프리미엄|콜) ×([\d.]+)", n))]
    icm_heavy = any(x >= 1.3 for x in icm) if post else any(x <= 0.8 for x in icm)
    result = [
        (bet, f"밸류 {word}", attack and not f.get("bluff")),
        (bet, f"블러프 {word}", attack and bool(f.get("bluff")) and cat != "draw"),
        (info, f"{word} 레인지가 폴러라이즈드", "폴러라이즈드" in aggr_shape),
        (info, f"{word} 레인지가 리니어·머지드", "리니어" in aggr_shape or "머지드" in aggr_shape),
        (info, "콜·체크 레인지가 캡드", "캡드" in passive_shape),
        (info, "빈도를 섞는 핸드(믹스)", 0 < max(f["raise"], f["call"]) < 0.95 or 0 < f["raise"] + f["call"] < 0.95),
    ]
    if post:
        one_pair = cat in ("top", "pair")
        river = len(board) == 5
        result += [
            (bet, "세미 블러프 벳", attack and bool(f.get("bluff")) and cat == "draw"),
            (bet, "레인지 벳(레인지 대부분이 벳)", (data.get("raise_pct") or 0) >= RANGE_BET),
            *[(info, f"내 핸드: {label}", key == cat) for key, label in CATEGORIES.items()],
        ]
        if facing:  # 콜 이유, 폴드 이유
            result += [
                (why, "팟 오즈가 맞아서 콜", passive),
                (why, "블러프 캐처로 콜(원 페어)", passive and one_pair),
                (why, "드로우로 콜(임플라이드 오즈)", passive and cat == "draw"),
                (why, "트랩: 강한 핸드를 콜로 숨김", passive and cat == "strong"),
                (out, "팟 오즈가 안 맞아서 폴드(필요 에퀴티보다 낮음)", fold),
                (out, "맞은 게 없어 폴드(에어)", fold and cat == "air"),
                (out, "원 페어지만 상대 벳 레인지에 밀려 폴드", fold and one_pair),
                (out, "드로우지만 오즈가 안 맞아 폴드", fold and cat == "draw"),
                (out, "ICM: 잃는 칩이 더 무거워 폴드", fold and icm_heavy),
            ]
        else:  # 체크 이유
            result += [
                (why, "쇼다운 밸류로 체크(원 페어)", passive and one_pair),
                (why, "포기 체크(맞은 게 없음)", passive and cat == "air"),
                (why, "프리 카드를 보는 체크(드로우)", passive and cat == "draw" and not river),
                (why, "슬로우플레이: 강한 핸드로 체크", passive and cat == "strong"),
            ]
        adv = data.get("advantage")
        if adv:  # 레인지·넛 어드밴티지(가장 센 상대와 비교, 둘 다 아니면 모든 보기가 거짓)
            result += [(info, f"{name} 어드밴티지가 {who}에게 있음", adv[key] == side)
                       for key, name in (("range", "레인지"), ("nut", "넛")) for side, who in (("me", "나"), ("opp", "상대"))]
        # 상대 성향에 맞춘 이유(상대 = 마지막 공격자, 없으면 남은 상대 가운데 첫 자리). 기준(균형) 상대면 내지 않는다
        leans = data.get("leans", {})
        opp = next((n for n in [last_aggressor(data)] if n in leans and n != data["actor"]), None) \
            or next((n for n in leans if n != data["actor"]), None)
        if opp and tuple(leans[opp]) != NO_LEAN:
            factor, sticky, _ = leans[opp]
            bluffing = attack and bool(f.get("bluff"))
            result += [
                (bet, "상대가 잘 접는 성향이라 블러프", bluffing and sticky < 0),
                (bet, "상대가 약한 패로 따라오는 성향이라 얇은 밸류", attack and not f.get("bluff") and sticky > 0 and one_pair),
                (info, "상대가 블러프를 적게 하는 성향(밸류 위주)", factor < 1),
                (info, "상대가 블러프를 많이 섞는 성향", factor > 1),
            ]
            if facing:
                result += [
                    (why, "상대가 블러프를 많이 섞어서 블러프 캐치", passive and one_pair and factor > 1),
                    (out, "상대 벳이 밸류 위주라 폴드", fold and factor < 1),
                ]
        tex = set(texture(board))
        options = [(info, f"보드: {t}", t in tex) for t in TEXTURES]
        result += [o for o in options if o[2]][:2] + [o for o in options if not o[2]][:3]
    else:
        pair = len(cls) == 2
        suited = cls.endswith("s")  # 플레이어빌리티는 수딧(플러시·스트레이트를 만들 수 있는)일 때만 본다. KJo 같은 오프수트는 아니다
        strong = cls in ORDER[:12]  # 차트 강도 상위(AA, KK, AKs …)
        call = next((o for o in data["options"] if o["token"] == "c"), None)
        me = next(x for x in data["seats"] if x["name"] == data["actor"])
        raiser = max((x for x in data["seats"] if x["name"] != data["actor"] and not x["folded"]), key=lambda x: x["bet"])
        # 셋 마이닝: 셋이 맞아도 받을 수 있는 건 레이저와 나 중 작은 스택(유효 스택)까지다(좌석 stack은 판 시작 때 전체 스택)
        cheap = bool(call) and call["to"] - me["bet"] < SET_MINE * min(me["stack"], raiser["stack"])
        in_position = me["seat"] > raiser["seat"]  # 좌석 번호가 클수록 포스트플랍에 나중에 행동한다(1 SB, 2 BB … 마지막 BTN)
        result += [
            (info, "푸시폴드 구간", "푸시폴드" in (data.get("depth_label") or "")),
            (why, "플레이어빌리티(수딧 핸드로 콜)", passive and facing and suited and not strong),
            (why, "인 포지션이라 콜(에퀴티 실현)", passive and facing and in_position),
            (why, "BB 디펜스(팟 오즈가 좋음)", passive and facing and data["actor"] == "BB"),
            (why, "트랩: 강한 핸드를 플랫 콜", passive and facing and strong),
        ]
        # 도미네이트: 오프수트 A·K·Q 하이(페어·수딧이 아닌)는 상대(또는 뒤에서 받을) 레인지의 같은 카드 더 강한 핸드에 밀린다
        dominated = fold and cls[0] in "AKQ" and cls.endswith("o")
        if any(h["token"][0] in "ra" for h in data["history"]):  # 레이즈를 받았을 때의 폴드 이유
            result += [
                (out, "이 상대 레인지에 비해 너무 약해 폴드", fold),
                (out, "도미네이트 위험(같은 카드의 더 강한 핸드에 밀림)", dominated),
                (out, "아웃 오브 포지션이라 폴드(에퀴티 실현이 어려움)", fold and not in_position),
                (out, "ICM: 올인 콜이 너무 비싸 폴드", fold and icm_heavy),
            ]
        elif facing:  # 아무도 레이즈하지 않았을 때(오픈할지)의 폴드 이유
            result += [
                (out, "오픈하기엔 너무 약해 폴드(뒤에 남은 사람이 많음)", fold),
                (out, "도미네이트 위험(같은 카드의 더 강한 핸드에 밀림)", dominated),
            ]
        if cheap:  # 콜이 싸지 않은 스팟에선 셋 마이닝을 보기로 내지 않는다(오답 보기로도 뜻이 잘못 전해진다)
            result.append((why, "셋 마이닝(유효 스택 5% 미만으로 페어 콜)", passive and pair and not strong))
    return result


def make_spot(seed: int | None = None, short: bool = False, leaks: dict[str, float] | None = None) -> dict:
    """무작위 스팟 문제. short면 10BB 이하 푸시폴드 프리플랍 문제만 낸다.
    leaks(누수 키 → 실수 수)가 있으면 LEAK_SHARE의 문제를 실수 수에 비례해 고른 누수 스팟에서 낸다(spot["leak"]에 이름)."""
    rng = random.Random(seed)
    postflop = not short and rng.random() < POSTFLOP_SHARE  # 한 번 정하면 다시 뽑아도 그대로(플랍 전에 끝나 다시 뽑을 때 프리플랍으로 기울지 않게)
    weights = {k: w for k, w in (leaks or {}).items() if w > 0}
    if weights and not short and rng.random() < LEAK_SHARE:
        want = rng.choices(list(weights), list(weights.values()))[0]
        drill_post = want in ("facing_bet", "lead", "river_bluff")
        for i in range(30):
            if i % 10 == 0:
                base = make_base(rng, hero=DRILL_HERO.get(want))
            spot = walk(rng, drill_post, base, want)
            if spot:
                return dict(spot, leak=DRILLS[want])
    for i in range(30):  # 누수 스팟에 닿지 못했으면 무작위 문제
        if i % 10 == 0:  # 같은 구간·스택으로 몇 번 다시 진행한다(스택을 매번 새로 뿌리면 계산 캐시가 맞지 않아 느리다)
            base = make_base(rng, short)
        spot = walk(rng, postflop, base)
        if spot:
            return spot
    raise RuntimeError("스팟을 만들지 못했습니다")


def hand_act(state: dict, token: str, seed: int | None = None) -> dict:
    """내 액션 token을 넣고 다음 내 결정(또는 핸드 끝)까지 진행한다."""
    state = copy_state(state)
    (state["post"] if state["board"] else state["line"]).append(token)
    if token == "f":
        return finish(state, note="내가 폴드해 핸드에서 빠졌습니다")
    rng = random.Random(seed)
    for _ in range(FOLLOW_TRIES):
        step = advance(rng, copy_state(state))
        if not (step.get("end") and not step["board"]):  # 플랍을 보거나 다음 내 결정이 있으면 그대로
            return step
    return step


def copy_state(state: dict) -> dict:
    return dict(state, line=list(state["line"]), board=list(state["board"]), post=list(state["post"]), deck=list(state["deck"]))


def advance(rng: random.Random, state: dict) -> dict:
    """상대는 모델 빈도로 행동시키고 보드를 깔며 내 다음 결정(또는 핸드 끝)까지 간다."""
    base, line, board, post, deck = state["base"], state["line"], state["board"], state["post"], state["deck"]
    for _ in range(80):
        data = range_view(query(base, line, board, post))
        if data["actor"] is None:
            if sum(not x["folded"] for x in data["seats"]) >= 2 and len(board) < 5:  # 다음 스트리트(올인이면 리버까지 런아웃)
                board += [deck.pop() for _ in range(3 if not board else 1)]
                continue
            return finish(state, data)
        if data["actor"] == state["hero"]:
            return dict(hero_spot(rng, base, line, board, post, data, state["combo"]), state=state)
        token = act(rng, data, draw(rng, own_range(data)))
        (post if data.get("street") else line).append(token)
    return finish(state)


def finish(state: dict, data: dict | None = None, note: str = "") -> dict:
    """핸드 끝 화면(테이블·트리). note가 있으면 끝난 사유로 보인다."""
    data = data or range_view(query(state["base"], state["line"], state["board"], state["post"]))
    view = view_of(data)
    return {"end": True, "state": state, "hero": state["hero"], "combo": state["combo"], "board": state["board"], "context": state["base"]["info"],
            "class": combo_class(state["combo"]), **view, "spot": note or view["spot"]}


def save(record: dict, folder: Path | None = None) -> str:
    """푼 문제 하나를 저장하고 파일 이름을 돌려준다."""
    folder = folder or QUIZ
    folder.mkdir(parents=True, exist_ok=True)
    name = datetime.now().strftime("%Y%m%d-%H%M%S-%f") + ".json"
    record = dict(record, saved=datetime.now().isoformat(timespec="seconds"))
    (folder / name).write_text(json.dumps(record, ensure_ascii=False, indent=1))
    return name
