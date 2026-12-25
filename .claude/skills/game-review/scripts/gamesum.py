"""마지막 게임 요약: 등수, 스택 흐름(BB), 큰 판, 탈락한 판, 라벨 정확도."""
import json, sys
from pokerkit import HandHistory
from pokerkit.notation import parse_action
from simulations.human import dead_small_blind, position
path = sys.argv[1]
labels = json.load(open(path.replace(".phhs", ".labels.json")))
hhs = list(HandHistory.load_all(open(path, "rb")))
alive_at = []; busted = {}; total = set()
for k, hh in enumerate(hhs):
    total |= set(hh.players)
    st = hh.create_state()
    for a in hh.actions:
        if st.can_burn_card(): st.burn_card("??")
        parse_action(st, a, hh.parse_value)
    for i, p in enumerate(hh.players):
        if st.stacks[i] == 0: busted[p] = k
N = len(total)
order = sorted(busted, key=lambda p: busted[p])
# 같은 판에 여러 명 탈락은 대략 같은 순위로
me_bust = busted.get("나")
place = N - sum(1 for p in busted if busted[p] < me_bust) if me_bust is not None else 1
print(f"참가 {N}명, 나는 {me_bust+1 if me_bust is not None else '-'}번째 판(전체 {len(hhs)}판 중)에서 탈락 → 약 {place}위 (ITM {max(1, round(N*0.2))}위까지)")
# 스택 흐름
mine = []
for k, hh in enumerate(hhs):
    if "나" not in hh.players: continue
    i = hh.players.index("나"); bb = max(hh.blinds_or_straddles)
    st = hh.create_state()
    for a in hh.actions:
        if st.can_burn_card(): st.burn_card("??")
        parse_action(st, a, hh.parse_value)
    holes = {int(a.split()[2][1:]) - 1: a.split()[3] for a in hh.actions if a.startswith("d dh")}
    acts = [a for a in hh.actions if not a.startswith("d dh")]
    mine.append(dict(k=k + 1, start=hh.starting_stacks[i] / bb, end=st.stacks[i] / bb, bb=bb, chips=hh.starting_stacks[i],
                     delta=(st.stacks[i] - hh.starting_stacks[i]) / bb, hole=holes[i], pos=position(i, len(hh.players), dead_small_blind(hh.blinds_or_straddles)),
                     board=" ".join(a.split()[2] for a in hh.actions if a.startswith("d db")), n=len(hh.players), level=f"{min(x for x in hh.blinds_or_straddles if x)}/{bb}",
                     others={hh.players[j]: holes[j] for j in holes if j != i and st.statuses[j]} ))
print("\n스택 흐름(판 번호: 칩 / BB 수, 블라인드):")
for m in mine[::15] + [mine[-1]]:
    print(f"  #{m['k']:3} {m['chips']:7,}칩 = {m['start']:5.0f}BB ({m['level']})")
print("\n가장 크게 이긴 판 / 진 판 (BB):")
for m in sorted(mine, key=lambda m: -m["delta"])[:5] + sorted(mine, key=lambda m: m["delta"])[:6]:
    print(f"  #{m['k']} {m['delta']:+6.1f}BB {m['pos']:6} {m['hole']} 보드 [{m['board']}] 스택 {m['start']:.0f}BB 상대 쇼다운 {m['others']}")
last = mine[-1]
print(f"\n마지막 판 #{last['k']}: {last['pos']} {last['hole']} 보드 [{last['board']}] 시작 {last['start']:.1f}BB → {last['end']:.1f}BB")
hh = hhs[last["k"] - 1]
print("  액션:", " · ".join(a for a in hh.actions if not a.startswith("d dh")))
# 라벨
lab, act = labels["labels"], labels["actual"]
print("\n내가 붙인 라벨 vs 실제:")
right = 0
for name, l in lab.items():
    a = act.get(name, "?"); base_ok = l.split(" + ")[0] == a.split(" + ")[0]; right += base_ok
    print(f"  {name:8} 라벨 {l:22} 실제 {a:24} {'기본 성향 맞음' if base_ok else '틀림'}")
print(f"  기본 성향 정확도 {right}/{len(lab)}")
