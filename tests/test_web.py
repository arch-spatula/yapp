import json
import random
import threading
import time
import unittest
import urllib.request

from simulations.hand import play_hand
from simulations.tournament import make_bots
from simulations.web import Hub, WebPlayer, serve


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
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    unittest.main()
