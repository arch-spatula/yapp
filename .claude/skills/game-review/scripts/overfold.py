"""내 폴드 분석: 포스트플랍 벳·레이즈를 받았을 때 MDF 대비 폴드 빈도, 폴드한 순간 상대 실제 핸드 상대 에쿼티 vs 콜 가격,
프리플랍 3벳 폴드·블라인드 폴드."""
import itertools, json, sys
from collections import Counter, defaultdict
from multiprocessing import Pool
from pokerkit import Card, Deck, HandHistory, Label, StandardHighHand
from pokerkit.notation import parse_action
from simulations.human import dead_small_blind, position

ME = "나"; STREET = {1: "플랍", 2: "턴", 3: "리버"}; ORDER = list(Label)
DECK = [repr(c) for c in Deck.STANDARD]

def equity(args):
    mine, others, board = args
    used = set(mine) | {c for h in others for c in h} | set(board)
    rest = [c for c in DECK if c not in used]
    win = tot = 0.0
    for run in itertools.combinations(rest, 5 - len(board)):
        b = "".join(board) + "".join(run)
        me = StandardHighHand.from_game("".join(mine), b)
        best = max(StandardHighHand.from_game("".join(h), b) for h in others)
        win += 1 if me > best else (0.5 if me == best else 0); tot += 1
    return win / tot

def kind(hole, board):
    """내 패 분류: 투페어+ / 탑페어·오버페어 / 중간·약한 페어 / 드로우 / 에어."""
    h = StandardHighHand.from_game("".join(hole), "".join(board)); lab = ORDER.index(h.entry.label)
    bh = ORDER.index(StandardHighHand.from_game("", "".join(board)).entry.label) if len(board) >= 5 else -1
    ranks = "23456789TJQKA"
    if lab >= 2 and lab != bh: return "투페어+"
    if lab == 1:
        pr = [r for r, n in Counter(c[0] for c in hole + board).items() if n == 2][0]
        top = max(ranks.index(c[0]) for c in board)
        if pr in [c[0] for c in hole]:
            if ranks.index(pr) >= top: return "탑페어·오버페어"
            return "중간·약한 페어"
    suits = Counter(c[1] for c in hole + board)
    if len(board) < 5 and any(n == 4 and any(c[1] == s for c in hole) for s, n in suits.items()): return "드로우"
    vals = {ranks.index(c[0]) for c in hole + board}
    if len(board) < 5 and any(len(set(range(lo, lo + 5)) & vals) == 4 for lo in range(0, 9)): return "드로우"
    return "에어"

def main():
    global rows
    rows = []; pre = defaultdict(Counter); pre_hands = defaultdict(list)
    for path in sys.argv[1:]:
        for k, hh in enumerate(HandHistory.load_all(open(path, "rb"))):
            if ME not in hh.players: continue
            n = len(hh.players); me = hh.players.index(ME); bb = max(hh.blinds_or_straddles)
            dead = dead_small_blind(hh.blinds_or_straddles)
            holes = {int(a.split()[2][1:]) - 1: [a.split()[3][i:i+2] for i in (0, 2)] for a in hh.actions if a.startswith("d dh")}
            st = hh.create_state(); raises = 0; i_opened = False; i_raised_pre = False
            for a in hh.actions:
                p = a.split()
                if p[0] != "d":
                    i = int(p[0][1:]) - 1
                    if i == me and p[1] in ("f", "cc", "cbr"):
                        street = st.street_index; to_call = st.checking_or_calling_amount
                        if street == 0:
                            pos = position(me, n, dead)
                            if raises == 2 and i_opened and not i_raised_pre:
                                pre["내 오픈에 3벳을 받음"][p[1]] += 1; pre_hands["3벳 폴드" if p[1] == "f" else "3벳 콜/4벳"].append("".join(holes[me]))
                            if raises == 1 and pos in ("SB", "BB") and to_call <= 2.5 * bb:
                                pre[f"{pos}에서 2.5BB 이하 오픈을 받음"][p[1]] += 1
                            if p[1] == "cbr":
                                if raises == 0: i_opened = True
                                i_raised_pre = raises >= 1
                        elif to_call > 0:
                            pot = st.total_pot_amount  # 상대 벳 포함
                            mdf = (pot - to_call) / pot  # = 팟/(팟+벳): 벳 전 팟 P, 벳 B → P/(P+B)... 아래에서 다시 계산
                            bet = to_call; before = pot - bet
                            mdf = before / (before + bet)
                            price = to_call / (pot + to_call)
                            board = [repr(c) for c in st.get_board_cards(0)]
                            others = [holes[j] for j in range(n) if j != me and st.statuses[j] and j in holes]
                            raised = any(x for x in st.bets if x) and sum(1 for x in st.bets if x) > 1 and st.bets[me] > 0
                            rows.append(dict(path=path.split("/")[-1][14:20], hand=k + 1, street=street, size=bet / before if before else 9,
                                             mdf=mdf, price=price, act={"f": "폴드", "cc": "콜", "cbr": "레이즈"}[p[1]], mine=holes[me],
                                             others=others, board=board, kind=kind(holes[me], board), facing="레이즈" if raised else "벳",
                                             bb=bet / bb))
                    if p[1] == "cbr" and st.street_index == 0: raises += 1
                if st.can_burn_card(): st.burn_card("??")
                parse_action(st, a, hh.parse_value)

    with Pool() as pool:
        eqs = pool.map(equity, [(r["mine"], r["others"], r["board"]) for r in rows], chunksize=4)
    for r, e in zip(rows, eqs): r["eq"] = e

    print(f"포스트플랍에서 벳·레이즈를 받은 결정 {len(rows)}번\n")
    print("스트리트·크기별 폴드 빈도 vs (1-MDF): 폴드가 1-MDF보다 크면 상대 블러프가 자동으로 이득이다")
    for street in (1, 2, 3):
        for lo, hi, name in ((0, 0.4, "작은 벳(≤40%)"), (0.4, 0.8, "중간 벳(40~80%)"), (0.8, 99, "큰 벳(80%+)")):
            g = [r for r in rows if r["street"] == street and lo < r["size"] <= hi]
            if not g: continue
            f = sum(r["act"] == "폴드" for r in g) / len(g); limit = 1 - sum(r["mdf"] for r in g) / len(g)
            print(f"  {STREET[street]} {name:12} {len(g):3}번: 폴드 {100*f:3.0f}% (허용 {100*limit:3.0f}%) {'← 과폴드' if f > limit + 0.05 else ''}")
    print("\n받은 공격 종류별: ")
    for fac in ("벳", "레이즈"):
        g = [r for r in rows if r["facing"] == fac]
        if g: print(f"  {fac:3} {len(g)}번 폴드 {100*sum(r['act']=='폴드' for r in g)/len(g):.0f}% (허용 {100*(1-sum(r['mdf'] for r in g)/len(g)):.0f}%)")

    folds = [r for r in rows if r["act"] == "폴드"]
    bad = [r for r in folds if r["eq"] >= r["price"]]
    print(f"\n폴드 {len(folds)}번 중 상대 실제 핸드 상대 에쿼티 ≥ 콜 가격(결과적으로 콜이 이득) {len(bad)}번 ({100*len(bad)/max(1, len(folds)):.0f}%)")
    by = defaultdict(lambda: [0, 0])
    for r in folds: by[r["kind"]][0] += 1; by[r["kind"]][1] += r["eq"] >= r["price"]
    for kd, (a, b) in sorted(by.items(), key=lambda x: -x[1][0]): print(f"  {kd:10} 폴드 {a:3}번, 그중 이득이던 콜 {b:3}번 ({100*b/a:.0f}%)")
    print("\n가장 아까운 폴드(앞서 있었는데 접음, 에쿼티-가격 큰 순):")
    for r in sorted(bad, key=lambda r: -(r["eq"] - r["price"]))[:20]:
        print(f"  [{r['path']}#{r['hand']}] {STREET[r['street']]} {''.join(r['mine'])} 보드 {' '.join(r['board'])} {r['facing']} {r['bb']:.1f}BB(팟의 {100*r['size']:.0f}%) "
              f"필요 {100*r['price']:.0f}% 실제 에쿼티 {100*r['eq']:.0f}% 상대 {[''.join(h) for h in r['others']]} [{r['kind']}]")
    calls = [r for r in rows if r["act"] == "콜"]
    print(f"\n참고: 콜 {len(calls)}번 중 결과적으로 손해(에쿼티 < 가격) {sum(r['eq'] < r['price'] for r in calls)}번")
    print("\n프리플랍:")
    for k2, c in pre.items(): tot = sum(c.values()); print(f"  {k2}: {tot}번 폴드 {100*c['f']/tot:.0f}% 콜 {100*c['cc']/tot:.0f}% 레이즈 {100*c['cbr']/tot:.0f}%")
    print("  3벳에 폴드한 핸드:", " ".join(sorted(pre_hands["3벳 폴드"])))

if __name__ == '__main__':
    main()
