import unittest

from simulations.board import analyze, cards_of, category, combo_class, is_combo, parse_board, texture
from simulations.range_table import range_view


class BoardTest(unittest.TestCase):
    def test_parse_board(self):
        self.assertEqual(parse_board("As,K?,??"), ["As", "K?", "??"])
        self.assertEqual(parse_board("As,xx,7c"), ["As", "7c"])  # 맞지 않는 칸은 버린다
        self.assertEqual(parse_board("As,As,7c"), [])  # 같은 카드 두 장은 안 된다

    def test_texture(self):
        self.assertEqual(texture(["Ah", "7c", "2d"]), ["A 하이", "레인보우", "끊김", "드라이"])
        self.assertEqual(texture(["9h", "8h", "7c"]), ["9 하이", "투톤 (플러시 드로우)", "연결됨 (스트레이트 가능)", "웻"])
        self.assertIn("모노톤", texture(["Kh", "8h", "3h"]))
        self.assertIn("페어드", texture(["Ks", "Kd", "4c"]))
        self.assertIn("모르는 칸은 무작위", texture(["K?", "9h", "8h"]))
        self.assertEqual(texture(["Ah", "7c"]), [])  # 플랍(3장)부터

    def test_category(self):
        board = ["Ah", "7c", "2d"]
        self.assertEqual(category(["As", "Kd"], board), "top")
        self.assertEqual(category(["7s", "7d"], board), "strong")  # 셋
        self.assertEqual(category(["Qs", "Qd"], board), "pair")  # 탑카드 아래 포켓 페어
        self.assertEqual(category(["Kh", "Qh"], ["Jh", "Th", "2c"]), "draw")
        self.assertEqual(category(["Kc", "Qd"], board), "air")

    def test_analyze(self):
        result = analyze({"A": {"AA": 1}, "B": {"72o": 1}}, ["Ks", "9d", "4c"], samples=300)
        self.assertGreater(result["players"]["A"]["equity"], 85)
        self.assertAlmostEqual(result["players"]["A"]["equity"] + result["players"]["B"]["equity"], 100, delta=0.5)
        self.assertEqual(result["classes"]["AA"], {"top": 1.0})  # 보드를 다 알면 클래스별로 정확히 센다
        # 모르는 칸이 있으면 클래스별 비율은 없다.
        self.assertEqual(analyze({"A": {"AA": 1}, "B": {"72o": 1}}, ["K?", "9d", "4c"], samples=100)["classes"], {})

    def test_end_of_tree_compares_ranges_on_board(self):
        data = range_view("line=f,f,f,f,f,r,f,f,c&board=Ah,7c,2d")  # CO 오픈, BB 콜
        self.assertEqual(set(data["ranges"]), {"CO", "BB"})
        self.assertEqual(data["focus"], "BB")  # 포스트플랍에 먼저 행동하는 자리
        players = data["analysis"]["players"]
        self.assertAlmostEqual(players["CO"]["equity"] + players["BB"]["equity"], 100, delta=0.5)
        self.assertLess(len(data["ranges"]["CO"]), 169)  # 오픈한 레인지만 남는다
        self.assertIsNone(range_view("line=f,f,f,f,f,r,f,f,c")["analysis"])  # 보드가 없으면 비교하지 않는다
        self.assertEqual(range_view("line=f,f,f,f,f,r,f,f,c&focus=CO")["focus"], "CO")
        self.assertNotIn("ranges", range_view("board=Ah,7c,2d"))  # 프리플랍 중에는 텍스처만
        self.assertEqual(range_view("board=Ah,7c,2d")["texture"][0], "A 하이")


if __name__ == "__main__":
    unittest.main()


class ComboTest(unittest.TestCase):
    def test_combo_helpers(self):
        self.assertTrue(is_combo("AhKh"))
        self.assertFalse(is_combo("AKs") or is_combo("AhAh") or is_combo("AxKh"))
        self.assertEqual([combo_class(c) for c in ["KhAh", "Td9c", "7s7d"]], ["AKs", "T9o", "77"])
        self.assertEqual(cards_of("AhKh", set()), [["Ah", "Kh"]])
        self.assertEqual(cards_of("AhKh", {"Kh"}), [])
        self.assertEqual(len(cards_of("AKs", {"Ah"})), 3)
