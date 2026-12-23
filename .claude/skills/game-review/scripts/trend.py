"""게임별 내 누수 지표 추이."""
import sys
from collections import Counter
from pokerkit import HandHistory
from pokerkit.notation import parse_action
from overfold import kind
from simulations.human import dead_small_blind, position

def game(path):
    c = Counter(); busted = {}; players = set()
    for k, hh in enumerate(HandHistory.load_all(open(path, "rb"))):
        players |= set(hh.players)
        holes = {int(a.split()[2][1:]) - 1: [a.split()[3][i:i+2] for i in (0, 2)] for a in hh.actions if a.startswith("d dh")}
        st = hh.create_state(); n = len(hh.players); dead = dead_small_blind(hh.blinds_or_straddles); bb = max(hh.blinds_or_straddles)
        me = hh.players.index("나") if "나" in hh.players else None
        raises = 0; first = True; opened_short = False; called = {}; bet_turn = False; pre_aggr = None
        for a in hh.actions:
            p = a.split()
            if p[0] != "d" and me is not None and int(p[0][1:]) - 1 == me and p[1] in ("f", "cc", "cbr"):
                street = st.street_index; to_call = st.checking_or_calling_amount
                if street == 0:
                    pos = position(me, n, dead)
                    if first:
                        c["hands"] += 1; first = False
                        c["vpip"] += p[1] != "f" and not (p[1] == "cc" and to_call == 0)
                        c["pfr"] += p[1] == "cbr"
                    if raises == 1:
                        c["3b_opp"] += 1; c["3b"] += p[1] == "cbr"
                        if to_call <= 2.5 * bb and pos == "BB": c["bb_opp"] += 1; c["bb_def"] += p[1] != "f"
                        if to_call <= 2.5 * bb and pos == "SB": c["sb_opp"] += 1; c["sb_flat"] += p[1] == "cc"
                    if raises == 0 and p[1] == "cbr":
                        eff = min(hh.starting_stacks[me], max(hh.starting_stacks[j] for j in range(n) if j != me)) / bb
                        opened_short = eff <= 25 and int(p[2]) < st.stacks[me] + st.bets[me]
                    if raises == 2 and opened_short:
                        c["short_open_3b"] += 1; c["short_open_fold"] += p[1] == "f"; opened_short = False
                elif to_call > 0:
                    before = st.total_pot_amount - to_call; mdf_allow = to_call / (before + to_call)
                    kd = kind(holes[me], [repr(x) for x in st.get_board_cards(0)])
                    if street in (1, 2):
                        c["face"] += 1; c["fold"] += p[1] == "f"; c["allow"] += mdf_allow
                    if kd == "중간·약한 페어": c["pair_face"] += 1; c["pair_fold"] += p[1] == "f"
                    if kd == "에어": c["air_face"] += 1; c["air_call"] += p[1] == "cc"
                    if street == 1 and p[1] == "cc": called[1] = True
                    if street == 2 and p[1] == "f" and called.get(1): c["flop_call_turn_fold"] += 1
                    if street == 2: c["turn_face_after_flop_call"] += called.get(1, False)
                    if street == 3 and p[1] == "f" and bet_turn: c["turn_bet_river_fold"] += 1
                if street == 2 and p[1] == "cbr" and to_call == 0: bet_turn = True
            if p[0] != "d" and p[1] == "cbr" and st.street_index == 0: raises += 1
            if st.can_burn_card(): st.burn_card("??")
            parse_action(st, a, hh.parse_value)
        for i, pl in enumerate(hh.players):
            if st.stacks[i] == 0 and pl not in busted: busted[pl] = k
    N = len(players); place = N - sum(1 for p, k in busted.items() if k < busted["나"]) if "나" in busted else 1
    return c, place, N

pct = lambda a, b: f"{100*a/b:3.0f}%" if b else "  - "
print(f"{'게임':22} {'등수':6} {'판':>4} {'VPIP/PFR':>9} {'3벳':>5} {'BB방어':>6} {'SB콜':>5} {'플랍·턴폴드(허용)':>14} {'약한페어폴드':>8} {'에어콜':>6} {'플랍콜→턴폴드':>10} {'턴벳→리버폴드':>9} {'숏오픈→3벳폴드':>10}")
for path in sys.argv[1:]:
    c, place, N = game(path)
    name = path.split("/")[-1].rsplit("-", 2)[0]
    print(f"{name:22} {place:2}/{N:<3} {c['hands']:4} {pct(c['vpip'],c['hands'])}/{pct(c['pfr'],c['hands'])} {pct(c['3b'],c['3b_opp'])} {pct(c['bb_def'],c['bb_opp'])} {pct(c['sb_flat'],c['sb_opp'])} "
          f"  {pct(c['fold'],c['face'])}({pct(c['allow'],c['face'])}) n{c['face']:<3} {c['pair_fold']:2}/{c['pair_face']:<2}  {c['air_call']:2}/{c['air_face']:<3} "
          f"  {c['flop_call_turn_fold']:2}/{c['turn_face_after_flop_call']:<2}       {c['turn_bet_river_fold']:2}        {c['short_open_fold']}/{c['short_open_3b']}")
