"""지정한 판들의 내 핸드·액션을 사람이 읽기 좋게(BB 단위)."""
import json, sys
from pokerkit import HandHistory
from pokerkit.notation import parse_action
from simulations.human import dead_small_blind, position
path = sys.argv[1]; want = sys.argv[2]
actual = json.load(open(path.replace(".phhs", ".labels.json")))["actual"]
hhs = list(HandHistory.load_all(open(path, "rb")))
if want == "swings":
    ks = []
    for k, hh in enumerate(hhs):
        if "나" not in hh.players: continue
        i = hh.players.index("나"); st = hh.create_state()
        for a in hh.actions:
            if st.can_burn_card(): st.burn_card("??")
            parse_action(st, a, hh.parse_value)
        s0 = hh.starting_stacks[i]
        if abs(st.stacks[i] - s0) >= 0.35 * s0: ks.append(k + 1)
else:
    ks = [int(x) for x in want.split(",")]
for k in ks:
    hh = hhs[k - 1]
    if "나" not in hh.players: continue
    n = len(hh.players); bb = max(hh.blinds_or_straddles); dead = dead_small_blind(hh.blinds_or_straddles)
    me = hh.players.index("나")
    holes = {int(a.split()[2][1:]) - 1: a.split()[3] for a in hh.actions if a.startswith("d dh")}
    st = hh.create_state(); out = []
    for a in hh.actions:
        p = a.split()
        if p[0] == "d" and p[1] == "db": out.append(f"[{p[2]}]")
        elif p[0] != "d":
            i = int(p[0][1:]) - 1
            who = "나" if i == me else f"{hh.players[i]}({position(i,n,dead)})"
            if p[1] == "f": out.append(f"{who} 폴드") if i == me or st.street_index > 0 else None
            elif p[1] == "cc": out.append(f"{who} {'체크' if st.checking_or_calling_amount == 0 else '콜'}")
            elif p[1] == "cbr": out.append(f"{who} {'올인 ' if int(p[2]) >= st.stacks[i] + st.bets[i] else ''}{int(p[2])/bb:.1f}")
            elif p[1] == "sm": out.append(f"{who} 쇼 {p[2]}" if len(p) > 2 else f"{who} 머크")
        if st.can_burn_card(): st.burn_card("??")
        parse_action(st, a, hh.parse_value)
    d = (st.stacks[me] - hh.starting_stacks[me]) / bb
    print(f"#{k} [{position(me,n,dead)} {holes[me]}, {hh.starting_stacks[me]/bb:.1f}BB, {n}인, 블라인드 {min(x for x in hh.blinds_or_straddles if x)}/{bb}] {d:+.1f}BB")
    print("   " + " · ".join(out))
