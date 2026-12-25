"""브라우저에서 테이블을 보며 직접 참여한다.

게임은 백그라운드 스레드에서 돌고, 사람 차례가 오면 테이블 상태(view)를 공개한 뒤
브라우저의 응답을 기다린다. 브라우저는 /view를 주기적으로 읽고 /answer로 응답한다.
플레이어가 관찰하며 붙이는 성향 라벨은 /label로 받아 언제든 바꿀 수 있다.
"""

import argparse
import json
import queue
import random
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from pokerkit import (AntePosting, BlindOrStraddlePosting, BoardDealing, CheckingOrCalling, ChipsPushing,
                      CompletionBettingOrRaisingTo, Folding, HandHistory, HoleCardsShowingOrMucking, HoleDealing, Label,
                      StandardHighHand, State)

from analysis import tuning
from analysis.leaks import load as load_records
from bots.styles import LABELS, MAJOR_LABELS
from simulations.cash import run_cash
from simulations.hand import chip_unit, record_path
from simulations.human import HumanPlayer, blinds_text, dead_small_blind, position
from simulations import quiz, reviews, tagging
from simulations.range_table import range_view
from simulations.tournament import load_structure, make_bots, run_tournament

PAGE = Path(__file__).with_name("web.html")
RANGES_PAGE = Path(__file__).with_name("ranges.html")
QUIZ_PAGE = Path(__file__).with_name("quiz.html")
TAG_PAGE = Path(__file__).with_name("tag.html")


class Hub:
    """게임 스레드와 웹 서버 사이에서 화면 상태와 응답을 주고받는다."""

    def __init__(self):
        self.view = {"version": 0, "prompt": {"kind": "wait"}}
        self.answers = queue.Queue()
        self.labels: dict[str, str] = {}
        self.tuned: bool | None = None  # 게임 끝 누수 조정 제안에 화면에서 고른 것(반영 True, 건너뛰기 False)
        self.lock = threading.Lock()

    def publish(self, view: dict) -> None:
        with self.lock:
            view["version"] = self.view["version"] + 1
            self.view = view

    def ask(self, view: dict) -> str:
        self.publish(view)
        while True:
            version, text = self.answers.get()
            if version == self.view["version"]:
                return text

    def answer(self, version: int, text: str) -> None:
        self.answers.put((version, text))


RANKS = "23456789TJQKA"


def hand_name(label: Label, ranks: list[str]) -> str:
    """족보 이름에 끝수를 붙인다(예: '9 원 페어', 'T·9 투 페어', 'A 하이 플러시'). ranks는 best_five 순서의 끝수."""
    top = ranks[0]
    return {Label.HIGH_CARD: f"{top} 하이", Label.ONE_PAIR: f"{top} 원 페어", Label.TWO_PAIR: f"{top}·{ranks[2]} 투 페어",
            Label.THREE_OF_A_KIND: f"{top} 트리플", Label.STRAIGHT: f"{top} 하이 스트레이트",
            Label.FLUSH: f"{top} 하이 플러시", Label.FULL_HOUSE: f"{top}·{ranks[3]} 풀하우스",
            Label.FOUR_OF_A_KIND: f"{top} 포카드",
            Label.STRAIGHT_FLUSH: "로열 플러시" if top == "A" else f"{top} 하이 스트레이트 플러시"}[label]


def best_five(cards) -> list:
    """다섯 장을 읽기 좋은 순서로: 같은 끝수가 많은 것부터, 그다음 높은 끝수. A-5 스트레이트는 A를 맨 뒤로."""
    ranks = [repr(c)[0] for c in cards]
    wheel = sorted(ranks, key=RANKS.index) == list("2345A")
    def key(c):
        r = repr(c)[0]
        return (-ranks.count(r), -(-1 if wheel and r == "A" else RANKS.index(r)))
    return sorted(cards, key=key)


def made_hand(hole, board) -> dict | None:
    """쇼다운에서 공개한 핸드의 족보. 보드가 다 깔리기 전이면 None.

    text는 '9 원 페어 · 1장 사용'처럼 족보와 내 카드를 몇 장 썼는지(보드 그대로·1장·2장), best는 족보를 이루는
    다섯 장, unused는 족보에 쓰지 않은 내 카드다(화면에서 내려서 보여 준다).
    """
    hole, board = list(hole), list(board)  # PokerKit의 get_board_cards는 제너레이터를 돌려준다
    if len(board) < 5:
        return None
    best = StandardHighHand.from_game(hole, board)
    singles = [StandardHighHand.from_game([card], board) for card in hole]
    if StandardHighHand.from_game([], board).entry == best.entry:
        used, best, kept = "보드 그대로", StandardHighHand.from_game([], board), []
    elif any(h.entry == best.entry for h in singles):
        i = next(i for i, h in enumerate(singles) if h.entry == best.entry)
        used, best, kept = "1장 사용", singles[i], [hole[i]]
    else:
        used, kept = "2장 사용", hole
    five = best_five(best.cards)
    name = hand_name(best.entry.label, [repr(c)[0] for c in five])
    return {"name": name, "used": used, "text": f"{name} · {used}", "best": [repr(c) for c in five],
            "unused": [repr(c) for c in hole if c not in kept], "span": NAME_SPAN.get(best.entry.label)}


# 족보 이름이 이미 말해 주는 앞쪽 장 수(best_five 순서). 나머지가 키커다. 스트레이트·풀하우스는 키커가 없다.
NAME_SPAN = {Label.HIGH_CARD: 1, Label.ONE_PAIR: 2, Label.TWO_PAIR: 4, Label.THREE_OF_A_KIND: 3, Label.FLUSH: 1,
             Label.FOUR_OF_A_KIND: 4}


def add_kickers(mades: list[dict]) -> None:
    """쇼다운에서 같은 이름의 족보가 둘 이상인데 다섯 장이 다르면, 승부가 갈린 키커까지 이름에 붙인다.

    예: A 하이 플러시 둘 → 'A 하이 플러시 (Q 키커)'와 'A 하이 플러시 (J 키커)'. 다섯 장 끝수가 같으면(찹) 붙이지 않는다.
    """
    groups = {}
    for made in mades:
        groups.setdefault(made["name"], []).append(made)
    for name, group in groups.items():
        span = group[0]["span"]
        ranks = [[c[0] for c in made["best"]] for made in group]
        if span is None or len({"".join(r) for r in ranks}) < 2:
            continue
        split = next(d for d in range(span, 5) if len({r[d] for r in ranks}) > 1)
        for made, r in zip(group, ranks):
            made["name"] = f"{name} ({'·'.join(r[span:split + 1])} 키커)"
            made["text"] = f"{made['name']} · {made['used']}"


class WebPlayer(HumanPlayer):
    def __init__(self, name: str, hub: Hub, title: str):
        self.hub = hub
        self.title = title
        self.state = None
        self.left = None  # 토너먼트: (남은 인원, 전체 인원, 상금 받는 순위)
        self.notice = []  # 직전 컬러업(칩 레이스) 결과. 그 뒤 첫 판이 끝날 때까지 보여 준다
        super().__init__(name, ask=self._ask, say=lambda line: None)  # 진행은 화면의 steps로 보여 준다

    def field(self, left: int, entries: int, paid: int) -> None:
        self.left = (left, entries, paid)

    def chip_race(self, lines: list[str]) -> None:
        self.notice = lines

    def hand_start(self, names: list[str], state: State) -> None:
        self.names = names
        self.seen = 0
        self.state = state

    def hand_over(self, state: State) -> None:
        self.state = state
        super().hand_over(state)
        self._ask("next")
        self.notice = []

    def act(self, state: State) -> None:
        self.state = state
        super().act(state)

    def _show_turn(self, state: State) -> None:
        self._show_new_operations(state)

    def _ask(self, prompt: str) -> str:
        if "[y/n]" in prompt:
            kind = "yesno"
        elif prompt == "next":
            kind = "next"
        else:
            kind = "action"
        return self.hub.ask(self.view(kind, prompt))

    def showdown(self) -> dict[int, dict]:
        """쇼다운에서 공개한 자리 → 족보(같은 이름끼리는 키커까지). 공개가 없으면 빈 dict."""
        state = self.state
        mades = {op.player_index: made_hand(op.hole_cards, state.get_board_cards(0)) for op in state.operations
                 if isinstance(op, HoleCardsShowingOrMucking) and op.hole_cards}
        mades = {i: made for i, made in mades.items() if made}
        add_kickers(list(mades.values()))
        return mades

    def steps(self) -> list[dict]:
        """이번 판 진행(사이드바). 스팟 문제의 액션 줄처럼 스트리트 표시(보드)와 액션 칩으로 쓴다. 금액은 BB."""
        state = self.state
        bb = max(state.blinds_or_straddles)
        dead_sb = dead_small_blind(state.blinds_or_straddles)

        def who(i):  # seat·stack·bet: 이 행동 직후 그 자리(화면이 행동을 하나씩 재생하는 데 쓴다)
            return {"name": "나" if self.names[i] == self.name else self.names[i],
                    "position": position(i, len(self.names), dead_sb), "me": self.names[i] == self.name,
                    "seat": i, "stack": state.starting_stacks[i] - put[i], "bet": street_bet[i]}

        def bbs(amount):
            return f"{round(amount / bb, 1):g}BB"

        mades = self.showdown()
        streets = iter(["플랍", "턴", "리버"])
        put = [0] * len(self.names)  # 판 전체에 낸 칩(올인 판정)
        street_bet = [0] * len(self.names)  # 이번 스트리트에 낸 칩
        bet_open = True  # 프리플랍은 블라인드가 베팅이라 첫 베팅도 레이즈다
        out = [{"kind": "street", "text": "프리플랍"}]
        forced = True  # 앤티·블라인드를 다 낼 때까지
        for op in state.operations:
            if forced and isinstance(op, (Folding, CheckingOrCalling, CompletionBettingOrRaisingTo, BoardDealing)):
                forced = False  # 첫 행동 직전: 블라인드를 낸 상태가 재생의 시작 화면이다
                out[0].update(starting=list(state.starting_stacks), stacks=[a - b for a, b in zip(state.starting_stacks, put)],
                              bets=list(street_bet))
            if isinstance(op, BoardDealing):
                out.append({"kind": "street", "text": next(streets, "보드"), "cards": [repr(c) for c in op.cards]})
                street_bet = [0] * len(self.names)
                bet_open = False
            elif isinstance(op, AntePosting):
                put[op.player_index] += op.amount
            elif isinstance(op, BlindOrStraddlePosting):
                put[op.player_index] += op.amount
                street_bet[op.player_index] += op.amount
            if isinstance(op, Folding):
                out.append({**who(op.player_index), "kind": "fold", "text": "폴드"})
            elif isinstance(op, CheckingOrCalling):
                put[op.player_index] += op.amount
                street_bet[op.player_index] += op.amount
                allin = op.amount and put[op.player_index] == state.starting_stacks[op.player_index]
                text = ("올인 콜 " if allin else "콜 ") + bbs(op.amount) if op.amount else "체크"
                out.append({**who(op.player_index), "kind": "call", "text": text})
            elif isinstance(op, CompletionBettingOrRaisingTo):
                i = op.player_index
                put[i] += op.amount - street_bet[i]
                street_bet[i] = op.amount
                verb = "올인" if put[i] == state.starting_stacks[i] else "레이즈" if bet_open else "벳"
                bet_open = True
                out.append({**who(i), "kind": "raise", "text": f"{verb} {bbs(op.amount)}"})
            elif isinstance(op, HoleCardsShowingOrMucking):
                cards = [repr(c) for c in op.hole_cards] if op.hole_cards else None
                made = mades.get(op.player_index) if cards else None
                out.append({**who(op.player_index), "kind": "show", "text": "공개" if cards else "머크", "cards": cards,
                            "made": made})
            elif isinstance(op, ChipsPushing):
                out += [{**who(i), "kind": "win", "text": f"+{bbs(amount)}"} for i, amount in enumerate(op.amounts) if amount]
        return out

    def view(self, kind: str, text: str) -> dict:
        state = self.state
        shown = {
            op.player_index: op.hole_cards
            for op in state.operations
            if isinstance(op, HoleCardsShowingOrMucking) and op.hole_cards
        }
        folded = {op.player_index for op in state.operations if isinstance(op, Folding)}
        mades = self.showdown()
        me = self.names.index(self.name)
        # 판이 끝나면 PokerKit이 hole_cards를 비우므로 딜링 기록에서 내 카드를 찾는다.
        mine = [c for op in state.operations if isinstance(op, HoleDealing) and op.player_index == me for c in op.cards]
        won = [0] * len(self.names)
        for op in state.operations:
            if isinstance(op, ChipsPushing):
                won = [w + a for w, a in zip(won, op.amounts)]
        seats = []
        for i, name in enumerate(self.names):
            cards = mine if i == me else shown.get(i)
            seats.append({
                "name": name,
                "position": position(i, len(self.names), dead_small_blind(state.blinds_or_straddles)),
                "stack": state.stacks[i],
                "bet": state.bets[i],
                "folded": i in folded,
                "cards": [repr(c) for c in cards] if cards else None,
                "me": i == me,
                "actor": i == state.actor_index,
                "won": won[i],  # 이번 판에 가져간 팟(판이 끝나야 0이 아니다)
                "made": mades.get(i),  # 쇼다운에서 공개한 족보
            })
        prompt = {"kind": kind, "text": text.strip("[] >").strip()}
        if kind == "action":
            prompt["to_call"] = state.checking_or_calling_amount
            prompt["can_fold"] = state.can_fold()
            prompt["unit"] = chip_unit(state)
            if state.can_complete_bet_or_raise_to():
                prompt["min_raise"] = state.min_completion_betting_or_raising_to_amount
                prompt["max_raise"] = state.max_completion_betting_or_raising_to_amount
        return {
            "title": self.title,
            "blinds": blinds_text(state),
            "field": dict(zip(("left", "entries", "paid"), self.left)) if self.left else None,
            "seats": seats,
            "board": [repr(c) for c in state.get_board_cards(0)],
            "pot": state.total_pot_amount,
            "unit": chip_unit(state),
            "notice": self.notice,
            "winners": [f"{self.names[i]} +{amount:,}" for i, amount in enumerate(won) if amount],
            "steps": self.steps(),
            "prompt": prompt,
        }


def serve(hub: Hub, port: int) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            url = urlsplit(self.path)
            if url.path == "/ranges.json":
                self._send(json.dumps(range_view(url.query), ensure_ascii=False).encode(), "application/json; charset=utf-8")
            elif url.path == "/ranges":
                self._send(RANGES_PAGE.read_bytes(), "text/html; charset=utf-8")
            elif url.path == "/quiz":
                self._send(QUIZ_PAGE.read_bytes(), "text/html; charset=utf-8")
            elif url.path == "/quiz/spot.json":  # 무작위 스팟 문제 하나(정답 포함, 페이지가 답한 뒤에 보인다)
                # ?short=1: 푸시폴드 문제만. 나머지는 내 기록의 누수 스팟을 실수 수에 비례해 더 자주 낸다
                self._json(quiz.make_spot(short="short" in parse_qs(url.query), leaks=quiz.leak_weights()))
            elif url.path == "/quiz/tag":
                self._send(TAG_PAGE.read_bytes(), "text/html; charset=utf-8")
            elif url.path == "/quiz/tag.json":  # 태깅 문제 하나(성향 봇들이 친 판들과 맞힐 자리의 성향)
                self._json(tagging.make_tag_quiz())
            elif url.path == "/reviews.json":  # 저장한 핸드 리뷰 목록
                self._json(reviews.listing())
            elif url.path == "/review.json":  # 리뷰 하나(없으면 null)
                self._json(reviews.load(parse_qs(url.query).get("id", [""])[0]))
            elif url.path == "/view":
                with hub.lock:
                    view = dict(hub.view, labels=hub.labels, styles=LABELS, major_styles=MAJOR_LABELS)
                    body = json.dumps(view, ensure_ascii=False).encode()
                self._send(body, "application/json; charset=utf-8")
            else:
                self._send(PAGE.read_bytes(), "text/html; charset=utf-8")

        def do_POST(self):
            data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if self.path == "/quiz/hand/act":  # 이어 풀기: 내 액션을 넣고 다음 결정(또는 핸드 끝)까지
                return self._json(quiz.hand_act(data["state"], data["token"]))
            if self.path == "/quiz/save":  # 푼 문제를 저장(사용자가 저장을 누를 때만)
                return self._json({"saved": quiz.save(data)})
            if self.path == "/review":  # 핸드 리뷰 저장(id가 있으면 덮어쓰기)
                return self._json(reviews.save(data))
            if self.path == "/review/delete":
                return self._json({"deleted": reviews.delete(data.get("id", ""))})
            if self.path == "/tuning":  # 게임 끝 제안에 고른 것. 반영을 누를 때만 저장한다
                proposal = hub.view.get("tuning")
                if proposal and data.get("apply"):
                    tuning.apply(proposal)
                hub.tuned = bool(proposal and data.get("apply"))
                return self._json({"applied": hub.tuned})
            if self.path == "/label":
                with hub.lock:
                    if data["label"].strip():
                        hub.labels[data["name"]] = data["label"].strip()
                    else:
                        hub.labels.pop(data["name"], None)
            else:
                hub.answer(data["version"], data["text"])
            self._send(b"{}", "application/json")

        def _json(self, value):
            self._send(json.dumps(value, ensure_ascii=False).encode(), "application/json; charset=utf-8")

        def _send(self, body: bytes, content_type: str):
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="브라우저에서 봇들과 토너먼트·캐시 게임을 합니다.")
    parser.add_argument("structure", help="simulations/structures/*.toml")
    parser.add_argument("--name", default="나")
    parser.add_argument("--players", type=int, help="토너먼트 참가 인원 (기본: 한 테이블)")
    parser.add_argument("--hands", type=int, default=200, help="캐시 게임 판 수")
    parser.add_argument("--seed", type=int, help="같은 게임을 다시 칠 때(기록 파일 이름의 숫자). 없으면 매번 새로 섞는다")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    if args.seed is None:
        args.seed = random.randrange(1_000_000)
    print(f"시드 {args.seed} (같은 게임을 다시 치려면 --seed {args.seed})")

    structure = load_structure(args.structure)
    rng = random.Random(args.seed)
    hub = Hub()
    cash = structure["format"] == "cash"
    players = structure["seats"] if cash else (args.players or structure.get("players", structure["seats"]))
    key = Path(args.structure).stem
    opponents = tuning.load().get("opponents", {}).get(key) or structure.get("opponents")
    if opponents is not structure.get("opponents"):
        print(f"반영한 누수 조정의 상대 구성으로 앉힙니다({tuning.TUNING})")
    bots = make_bots(players - 1, rng, opponents)
    bots[args.name] = WebPlayer(args.name, hub, structure["name"])

    hands = []

    def game():
        if cash:
            net = run_cash(structure, bots, args.hands, rng, record=hands)
            lines = [f"{p}: {chips:+}" for p, chips in sorted(net.items(), key=lambda kv: -kv[1])]
        else:
            result = run_tournament(structure, bots, rng, record=hands)
            lines = [f"{place}위 {p}" for p, place in sorted(result.places.items(), key=lambda kv: kv[1])]
        actual = {name: bot.style.label for name, bot in bots.items() if hasattr(bot, "style")}
        # 누수 조정 제안: 이번 게임과 이전 기록으로 퀴즈 비중·상대 구성을 다시 계산한다(반영은 화면에서 고른다)
        older = sorted(Path("records").glob("*.phhs"), key=lambda p: p.stat().st_mtime)[-(tuning.GAMES - 1):]
        proposal = tuning.propose(hands, [load_records([p]) for p in older], args.name, key,
                                  structure.get("opponents", []), players - 1)
        hub.publish({"title": structure["name"], "prompt": {"kind": "done"}, "results": lines, "actual": actual,
                     "tuning": proposal})

    server = serve(hub, args.port)
    url = f"http://127.0.0.1:{args.port}/"
    print(f"{url} 에서 플레이하세요. 끝내려면 Ctrl+C")
    webbrowser.open(url)
    thread = threading.Thread(target=game, daemon=True)
    thread.start()
    try:
        thread.join()
        proposal = hub.view.get("tuning")
        if proposal and hub.tuned is None:  # 화면에서 고르지 않았으면 터미널에서 묻는다
            print("대회가 끝났습니다.\n")
            tuning.ask(proposal, "반영할까요? [y/N] (답하면 기록을 저장하고 종료합니다) ")
        else:
            if proposal:
                print(f"화면에서 누수 조정을 {'반영했습니다' if hub.tuned else '건너뛰었습니다'}.")
            input("대회가 끝났습니다. Enter를 누르면 저장하고 종료합니다.")
    except (KeyboardInterrupt, EOFError):
        pass
    finally:
        path = record_path(args.structure, args.seed)
        path.parent.mkdir(exist_ok=True)
        with path.open("wb") as fp:
            HandHistory.dump_all(hands, fp)
        # 내가 붙인 라벨과 실제 성향을 나란히 남겨 나중에 관찰이 맞았는지 비교한다.
        actual = {name: bot.style.label for name, bot in bots.items() if hasattr(bot, "style")}
        labels_path = path.with_suffix(".labels.json")
        labels_path.write_text(json.dumps({"labels": hub.labels, "actual": actual}, ensure_ascii=False, indent=2))
        print(f"\n{len(hands)}판 저장 → {path}\n라벨 저장 → {labels_path}")
