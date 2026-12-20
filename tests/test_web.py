import json
import random
import threading
import time
import unittest
import urllib.request

from simulations.hand import play_hand
from simulations.tournament import make_bots
from simulations.web import Hub, WebPlayer, range_view, serve


def answer_until_done(hub, done, replies):
    """브라우저 대신 view를 읽고 응답한다. 받은 view를 순서대로 모은다."""
    seen, last = [], 0
    while not done.is_set():
        view = hub.view
        if view["version"] != last:
            last = view["version"]
            seen.append(view)
            hub.answer(last, replies.get(view["prompt"]["kind"], "c"))
        time.sleep(0.001)
    return seen


class WebPlayerTest(unittest.TestCase):
    def test_hand_through_hub(self):
        hub = Hub()
        rng = random.Random(1)
        names = ["나"] + [f"봇{i}" for i in range(5)]
        players = [WebPlayer("나", hub, "테스트")] + list(make_bots(5, rng).values())
        done = threading.Event()
        result = {}

        def game():
            result["state"], _ = play_hand(players, (20000,) * 6, 100, 200, 0, rng, names)
            done.set()

        threading.Thread(target=game, daemon=True).start()
        views = answer_until_done(hub, done, {"next": "next"})

        action = next(v for v in views if v["prompt"]["kind"] == "action")
        self.assertEqual(len(action["seats"]), 6)
        me = next(s for s in action["seats"] if s["me"])
        self.assertEqual(len(me["cards"]), 2)
        self.assertTrue(me["actor"])
        others = [s for s in action["seats"] if not s["me"]]
        self.assertTrue(all(s["cards"] is None for s in others), "남의 카드는 쇼다운 전에 보이면 안 된다")
        self.assertEqual(views[-1]["prompt"]["kind"], "next")
        self.assertFalse(result["state"].status)

    def test_http_view_and_answer(self):
        hub = Hub()
        server = serve(hub, 0)
        port = server.server_address[1]
        hub.publish({"prompt": {"kind": "next"}})
        view = json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/view"))
        self.assertEqual(view["prompt"]["kind"], "next")
        self.assertEqual(json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/view?t=1"))["version"], view["version"])

        body = json.dumps({"version": view["version"], "text": "next"}).encode()
        urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{port}/answer", data=body))
        self.assertEqual(hub.answers.get(timeout=1), (view["version"], "next"))
        def post(path, data):
            urllib.request.urlopen(urllib.request.Request(
                f"http://127.0.0.1:{port}{path}", data=json.dumps(data, ensure_ascii=False).encode()))

        post("/label", {"name": "봇3", "label": "LAG"})
        view = json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/view"))
        self.assertEqual(view["labels"], {"봇3": "LAG"})
        self.assertEqual(view["styles"][:2], ["TAG", "LAG"])
        self.assertIn("유리대포", view["styles"])
        self.assertIn("틸터", view["major_styles"])
        self.assertNotIn("트래퍼", view["major_styles"])
        self.assertIn("트래퍼", view["styles"])
        post("/label", {"name": "봇3", "label": ""})
        view = json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/view"))
        self.assertEqual(view["labels"], {})

        page = urllib.request.urlopen(f"http://127.0.0.1:{port}/").read().decode()
        self.assertIn("<title>yapp 테이블</title>", page)
        self.assertIn('href="/ranges"', page)
        page = urllib.request.urlopen(f"http://127.0.0.1:{port}/ranges").read().decode()
        self.assertIn("<title>yapp 레인지 표</title>", page)
        data = json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/ranges.json?base=FISH&trait=ACE_MAGNET&depth=deep"))
        self.assertEqual((data["label"], data["depth"]), ("피쉬 + 에이스 매그넷", "deep"))
        server.shutdown()
        server.server_close()


class RangeViewTest(unittest.TestCase):
    def test_range_view(self):
        data = range_view("")
        self.assertEqual((data["base"], data["depth"], data["label"]), ("TAG", "mid", "TAG"))
        self.assertEqual(len(data["grid"]), 13)
        self.assertEqual([d["name"] for d in data["depths"]], ["deep", "mid", "short", "push"])
        first = data["rows"][0]
        self.assertTrue(first["title"].startswith("오픈 UTG"))
        self.assertIn("AA", first["raise"])
        self.assertFalse(set(first["raise"]) & set(first["call"]))  # 레이즈 핸드는 콜 칸에 다시 넣지 않는다

    def test_push_depth_and_unknown_values(self):
        data = range_view("base=NOPE&trait=NOPE&depth=push")
        self.assertEqual((data["base"], data["selected_traits"]), ("TAG", []))
        self.assertEqual(len(data["rows"]), 2)
        self.assertEqual(range_view("depth=zzz")["depth"], "mid")


if __name__ == "__main__":
    unittest.main()
