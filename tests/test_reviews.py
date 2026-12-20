import json
import tempfile
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

from simulations import reviews
from simulations.web import Hub, serve


class ReviewTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self.tmp.name) / "reviews"
        patcher = mock.patch.object(reviews, "REVIEWS", self.folder)  # 실제 records/reviews/에 쓰지 않는다
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.tmp.cleanup)

    def test_save_overwrite_list_delete(self):
        state = {"line": ["f", "r"], "holds": {"CO": ["AhKh"]}, "board": ["Ks", "7d", "2c", "", ""]}
        first = reviews.save({"title": "CO 오픈", "memo": "m", "thinking": "생각", "ai_review": "AI", "state": state})
        self.assertEqual(reviews.load(first["id"])["state"], state)
        self.assertEqual(first["created"], first["updated"])
        again = reviews.save({"id": first["id"], "title": "CO 오픈 (고침)", "state": state})
        self.assertEqual((again["id"], again["created"]), (first["id"], first["created"]))  # 덮어써도 생성 시각은 그대로
        self.assertEqual(reviews.load(first["id"])["title"], "CO 오픈 (고침)")
        other = reviews.save({"title": "두 번째", "state": {}})
        self.assertEqual([r["id"] for r in reviews.listing()], [other["id"], first["id"]])  # 최근 수정 순
        self.assertTrue(reviews.delete(first["id"]))
        self.assertIsNone(reviews.load(first["id"]))
        self.assertEqual(len(reviews.listing()), 1)

    def test_rejects_unsafe_ids(self):
        self.assertIsNone(reviews.load("../../etc/passwd"))
        self.assertFalse(reviews.delete("../x"))
        new = reviews.save({"id": "../evil", "title": "t", "state": "not a dict"})  # 모르는 id는 새로 만든다
        self.assertRegex(new["id"], reviews.ID)
        self.assertEqual(new["state"], {})

    def test_http_routes(self):
        server = serve(Hub(), 0)
        self.addCleanup(server.shutdown)
        base = f"http://127.0.0.1:{server.server_address[1]}"
        post = lambda path, body: json.loads(urllib.request.urlopen(urllib.request.Request(
            base + path, json.dumps(body).encode(), {"Content-Type": "application/json"})).read())
        get = lambda path: json.loads(urllib.request.urlopen(base + path).read())
        saved = post("/review", {"title": "리뷰", "thinking": "벳할까 체크할까", "state": {"line": ["f"]}})
        self.assertEqual(get("/reviews.json")[0]["title"], "리뷰")
        self.assertEqual(get("/review.json?id=" + saved["id"])["thinking"], "벳할까 체크할까")
        self.assertEqual(post("/review/delete", {"id": saved["id"]}), {"deleted": True})
        self.assertIsNone(get("/review.json?id=" + saved["id"]))
        self.assertFalse(self.folder.joinpath(saved["id"] + ".json").exists())
