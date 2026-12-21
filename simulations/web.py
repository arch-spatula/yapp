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

from pokerkit import ChipsPushing, Folding, HandHistory, HoleCardsShowingOrMucking, HoleDealing, State

from bots.styles import LABELS, MAJOR_LABELS
from simulations.cash import run_cash
from simulations.hand import CHIP_UNIT, record_path
from simulations.human import HumanPlayer, blinds_text, dead_small_blind, position
from simulations import quiz, reviews
from simulations.range_table import range_view
from simulations.tournament import load_structure, make_bots, run_tournament

PAGE = Path(__file__).with_name("web.html")
RANGES_PAGE = Path(__file__).with_name("ranges.html")
QUIZ_PAGE = Path(__file__).with_name("quiz.html")


class Hub:
    """게임 스레드와 웹 서버 사이에서 화면 상태와 응답을 주고받는다."""

    def __init__(self):
        self.view = {"version": 0, "prompt": {"kind": "wait"}}
        self.answers = queue.Queue()
        self.labels: dict[str, str] = {}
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


class WebPlayer(HumanPlayer):
    def __init__(self, name: str, hub: Hub, title: str):
        self.hub = hub
        self.title = title
        self.log: list[str] = []
        self.state = None
        super().__init__(name, ask=self._ask, say=lambda line: self.log.append(line.strip()))

    def hand_start(self, names: list[str], state: State) -> None:
        self.names = names
        self.seen = 0
        self.state = state
        self.log = []

    def hand_over(self, state: State) -> None:
        self.state = state
        super().hand_over(state)
        self._ask("next")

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

    def view(self, kind: str, text: str) -> dict:
        state = self.state
        shown = {
            op.player_index: op.hole_cards
            for op in state.operations
            if isinstance(op, HoleCardsShowingOrMucking) and op.hole_cards
        }
        folded = {op.player_index for op in state.operations if isinstance(op, Folding)}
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
            })
        prompt = {"kind": kind, "text": text.strip("[] >").strip()}
        if kind == "action":
            prompt["to_call"] = state.checking_or_calling_amount
            prompt["can_fold"] = state.can_fold()
            prompt["unit"] = CHIP_UNIT
            if state.can_complete_bet_or_raise_to():
                prompt["min_raise"] = state.min_completion_betting_or_raising_to_amount
                prompt["max_raise"] = state.max_completion_betting_or_raising_to_amount
        return {
            "title": self.title,
            "blinds": blinds_text(state),
            "seats": seats,
            "board": [repr(c) for c in state.get_board_cards(0)],
            "pot": state.total_pot_amount,
            "winners": [f"{self.names[i]} +{amount:,}" for i, amount in enumerate(won) if amount],
            "log": self.log[-40:],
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
                self._json(quiz.make_spot())
            elif url.path == "/quiz/hand.json":  # 핸드 이어 풀기: 새 핸드의 첫 결정
                self._json(quiz.new_hand())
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
            if self.path == "/quiz/hand/act":  # 핸드 이어 풀기: 내 액션을 넣고 다음 결정(또는 핸드 끝)까지
                return self._json(quiz.hand_act(data["state"], data["token"]))
            if self.path == "/quiz/save":  # 푼 문제를 저장(사용자가 저장을 누를 때만)
                return self._json({"saved": quiz.save(data)})
            if self.path == "/review":  # 핸드 리뷰 저장(id가 있으면 덮어쓰기)
                return self._json(reviews.save(data))
            if self.path == "/review/delete":
                return self._json({"deleted": reviews.delete(data.get("id", ""))})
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
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()

    structure = load_structure(args.structure)
    rng = random.Random(args.seed)
    hub = Hub()
    cash = structure["format"] == "cash"
    players = structure["seats"] if cash else (args.players or structure["seats"])
    bots = make_bots(players - 1, rng)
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
        hub.publish({"title": structure["name"], "prompt": {"kind": "done"}, "results": lines, "actual": actual})

    server = serve(hub, args.port)
    url = f"http://127.0.0.1:{args.port}/"
    print(f"{url} 에서 플레이하세요. 끝내려면 Ctrl+C")
    webbrowser.open(url)
    thread = threading.Thread(target=game, daemon=True)
    thread.start()
    try:
        thread.join()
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
