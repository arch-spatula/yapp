"""게임이 끝날 때 최근 기록의 누수로 스팟 문제 비중과 누수 연습 상대 구성을 다시 계산해 제안하고, 반영하면 저장한다.

저장은 records/tuning.json(개인 기록이라 git에 올리지 않는다):
  {"quiz": {누수 키: 실수 수}, "opponents": {구조 파일 이름: [성향, ...] (나를 뺀 자리 수만큼)}}
퀴즈(simulations.quiz.leak_weights)와 플레이(simulations.web)가 이 파일을 따른다.
"""

import argparse
import json
from collections import Counter
from pathlib import Path

from analysis.leaks import DRILLS, drill_counts, overfolds, weights_of
from bots.styles import style_of

TUNING = Path("records") / "tuning.json"
GAMES = 5  # 최근 이만큼의 게임(이번 게임 포함)으로 센다
QUIZ_SHARE = 0.6  # 스팟 문제 중 누수 문제의 비율(simulations.quiz.LEAK_SHARE)
SHIFT = 0.3  # 상대 구성에서 누수를 벌주는 성향으로 옮기는 자리의 비율(나머지는 구조 파일의 구성을 고르게)
# 누수 → 그 누수를 벌주는 성향(bots/styles.py 표기). 구조 파일 opponents에 있는 것만 쓴다
PUNISHERS = {
    "sb_open": ["BALANCED_REG", "BALANCED_REG+CHECK_RAISER", "LAG"],  # SB 콜 뒤 BB의 폴라 스퀴즈
    "vs_3bet": ["LAG", "LAG+CHECK_RAISER", "BALANCED_REG"],  # 뒷자리 오픈에 3벳이 많다
    "facing_bet_over": ["LAG", "LAG+CHECK_RAISER", "GLASS_CANNON", "BALANCED_REG"],  # 에어로 배럴·레이즈
    "facing_bet_under": ["TAG", "TAG+CHECK_RAISER", "NIT+TRAPPER"],  # 밸류 위주로 벳한다
    "lead": ["LAG", "LAG+CHECK_RAISER"],  # 먼저 한 벳에 자주 레이즈한다(raise_donk)
    "river_bluff": ["TAG+HERO_CALLER"],  # 리버에 가볍게 콜한다
}


def load() -> dict:
    return json.loads(TUNING.read_text()) if TUNING.exists() else {}


def save(settings: dict) -> None:
    TUNING.parent.mkdir(exist_ok=True)
    TUNING.write_text(json.dumps(settings, ensure_ascii=False, indent=1))


def lineup(base: list[str], seats: int, weights: dict[str, float], overfold: bool) -> list[str]:
    """나를 뺀 seats자리의 상대 구성. 1-SHIFT는 base를 고르게, SHIFT는 누수(실수 수 비율)를 벌주는 성향에게 나눈다."""
    total = sum(weights.values())
    share = Counter({t: (1 - SHIFT) / len(base) if total else 1 / len(base) for t in base})
    for key, w in weights.items():
        if not w:
            continue
        group = [t for t in PUNISHERS[key if key != "facing_bet" else f"facing_bet_{'over' if overfold else 'under'}"]
                 if t in share]
        if not group:  # 벌주는 성향이 이 구조에 없으면 그 몫을 고르게 나눈다
            group = base
        for t in group:
            share[t] += SHIFT * w / total / len(group)
    exact = {t: share[t] * seats for t in base}
    counts = {t: int(x) for t, x in exact.items()}
    for t in sorted(base, key=lambda t: counts[t] - exact[t])[:seats - sum(counts.values())]:  # 남는 자리는 나머지가 큰 순
        counts[t] += 1
    return [t for t in base for _ in range(counts[t])]


def propose(hands: list, older: list, player: str, structure_key: str, base: list[str], seats: int) -> dict:
    """이번 게임 hands와 이전 게임 older(각각 HandHistory 목록의 목록, 오래된 순)로 제안을 만든다."""
    games = (older + [hands])[-GAMES:]
    c, now = Counter(), Counter()
    for game in games:
        for hh in game:
            drill_counts(hh, player, c)
    for hh in hands:
        drill_counts(hh, player, now)
    weights, this_game = weights_of(c), weights_of(now)
    settings = load()
    old_quiz = settings.get("quiz")
    total, old_total = sum(weights.values()), sum((old_quiz or {}).values())
    pct = lambda w, t: round(100 * QUIZ_SHARE * w / t) if t else 0
    leaks = [{"key": k, "label": DRILLS[k], "game": round(this_game[k], 1), "recent": round(weights[k], 1),
              "quiz_old": pct((old_quiz or {}).get(k, 0), old_total) if old_quiz is not None else None,
              "quiz_new": pct(weights[k], total)} for k in DRILLS]
    proposal = {"games": len(games), "leaks": leaks, "quiz": weights, "overfold": overfolds(c), "structure": structure_key}
    if base:
        old = Counter(settings.get("opponents", {}).get(structure_key) or lineup(base, seats, {}, False))
        new = lineup(base, seats, weights, overfolds(c))
        proposal["opponents"] = new
        proposal["lineup"] = [{"style": style_of(t).label, "old": old[t], "new": new.count(t)} for t in base]
    return proposal


def apply(proposal: dict) -> None:
    settings = load()
    settings["quiz"] = proposal["quiz"]
    if "opponents" in proposal:
        settings.setdefault("opponents", {})[proposal["structure"]] = proposal["opponents"]
    save(settings)


def summary(proposal: dict) -> str:
    """터미널에 보일 제안 요약."""
    lines = [f"누수 조정 제안 (최근 {proposal['games']}게임): 누수 스팟 · 이번 게임 실수 · 최근 실수 · 퀴즈 비중"]
    for l in proposal["leaks"]:
        old = "" if l["quiz_old"] in (None, l["quiz_new"]) else f"{l['quiz_old']}% → "
        lines.append(f"  {l['label']:16} {l['game']:>4} {l['recent']:>5}   {old}{l['quiz_new']}%")
    changed = [r for r in proposal.get("lineup", []) if r["old"] != r["new"]]
    if changed:
        side = "더 접는" if proposal["overfold"] else "덜 접는"
        lines.append(f"다음 게임 상대 구성(포스트플랍 벳에 {side} 쪽): " + ", ".join(f"{r['style']} {r['old']}→{r['new']}" for r in changed))
    return "\n".join(lines)


def ask(proposal: dict, prompt: str = "반영할까요? [y/N] ") -> bool:
    """제안을 보여 주고 y면 반영한다."""
    print(summary(proposal))
    yes = input(prompt).strip().lower() == "y"
    if yes:
        apply(proposal)
    print(f"반영했습니다 → {TUNING}" if yes else "건너뛰었습니다")
    return yes


if __name__ == "__main__":
    from analysis.leaks import load as load_records
    from simulations.tournament import load_structure

    parser = argparse.ArgumentParser(description="저장된 최근 기록으로 누수 조정(퀴즈 비중·상대 구성)을 제안하고 y면 반영합니다.")
    parser.add_argument("structure", help="simulations/structures/*.toml (상대 구성을 바꿀 게임)")
    parser.add_argument("--name", default="나")
    args = parser.parse_args()
    structure = load_structure(args.structure)
    paths = sorted(Path("records").glob("*.phhs"), key=lambda p: p.stat().st_mtime)[-GAMES:]
    if not paths:
        raise SystemExit("records/에 게임 기록이 없습니다")
    games = [load_records([p]) for p in paths]
    seats = structure["seats"] if structure["format"] == "cash" else structure.get("players", structure["seats"])
    ask(propose(games[-1], games[:-1], args.name, Path(args.structure).stem, structure.get("opponents", []), seats - 1))
