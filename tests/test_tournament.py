import random
import unittest
from collections import Counter
from pathlib import Path

from bots.styles import BASE_STYLES, CONFLICTS, MAX_TRAITS, TRAITS, chen_score
from pokerkit import Card
from simulations.cash import run_cash
from simulations.tournament import (Table, balance, chip_race, chip_unit_at, hand_minutes, level_at, load_structure, make_bots,
                                    run_tournament)

STRUCTURES = Path("simulations/structures")


class ChenScoreTest(unittest.TestCase):
    def test_known_hands(self):
        cases = {"AsAh": 20, "KsKh": 16, "AsKs": 12, "2s2h": 5, "7s2h": -1, "JsTs": 9}
        for cards, score in cases.items():
            self.assertEqual(chen_score(Card.parse(cards)), score, cards)


class LoadStructureTest(unittest.TestCase):
    def test_rejects_amounts_off_chip_unit(self):
        import tempfile
        with tempfile.NamedTemporaryFile("w", suffix=".toml") as fp:
            fp.write('name = "x"\nformat = "tournament"\nseats = 9\nstart_chips = 20000\nlevel_minutes = 10\nlevels = [[50, 100, 0]]\n')
            fp.flush()
            with self.assertRaises(ValueError):
                load_structure(fp.name)


class MakeBotsTest(unittest.TestCase):
    def test_names_hide_styles(self):
        bots = make_bots(35, random.Random(0))  # 4테이블(36명)에서 나를 뺀 수
        self.assertEqual(len(set(bots)), 35)
        words = [w for s in BASE_STYLES + TRAITS for w in (s.name, s.label)]
        self.assertFalse(any(w in name for name in bots for w in words))

    def test_base_styles_follow_field_weights(self):
        bots = [bot for seed in range(400) for bot in make_bots(9, random.Random(seed)).values()]
        counts = Counter(bot.style.name.split("+")[0] for bot in bots)
        weights = {s.name: s.weight / sum(x.weight for x in BASE_STYLES) for s in BASE_STYLES}
        for name, weight in weights.items():
            self.assertAlmostEqual(counts[name] / len(bots), weight, delta=0.02, msg=name)

    def test_traits_fit_base_and_do_not_conflict(self):
        bots = [bot for seed in range(400) for bot in make_bots(9, random.Random(seed)).values()]
        by_name = {t.name: t for t in TRAITS}
        trait_counts = Counter()
        for bot in bots:
            base_name, *trait_names = bot.style.name.split("+")
            base = next(s for s in BASE_STYLES if s.name == base_name)
            traits = [by_name[n] for n in trait_names]
            self.assertLessEqual(len(traits), MAX_TRAITS)
            self.assertTrue(all(base in t.fits for t in traits), bot.style.name)
            self.assertFalse(any(frozenset({a, b}) in CONFLICTS for a in traits for b in traits), bot.style.name)
            trait_counts[len(traits)] += 1
        self.assertTrue(trait_counts[0] and trait_counts[1] and trait_counts[2])  # 습관 없는 봇도, 둘 붙은 봇도 있다


class LevelTest(unittest.TestCase):
    def test_levels_follow_structure_then_double(self):
        s = {"level_minutes": 10, "levels": [[100, 200, 0], [200, 400, 50]]}
        self.assertEqual(level_at(s, 0), (1, 100, 200, 0))
        self.assertEqual(level_at(s, 10), (2, 200, 400, 50))
        self.assertEqual(level_at(s, 20.5), (3, 400, 800, 100))

    def test_short_handed_hands_are_faster(self):
        # 9인은 한 판 2분, 인원이 적을수록 빨리 돌아 같은 레벨에서 더 많은 판을 친다
        self.assertEqual(hand_minutes(9), 2)
        self.assertLess(hand_minutes(2), 1)
        self.assertLess(hand_minutes(3), hand_minutes(6))


class BalanceTest(unittest.TestCase):
    def test_merges_and_evens_tables(self):
        tables = [Table(1, list("abcdefghi"), 9), Table(2, list("jk"), 9), Table(3, list("lmn"), 9)]
        balance(tables, 9, random.Random(0))
        self.assertEqual(sorted(len(t.players) for t in tables), [7, 7])
        self.assertEqual(sorted(sum((t.players for t in tables), [])), list("abcdefghijklmn"))

    def test_broken_table_players_draw_any_seat(self):
        # 깨진 테이블의 플레이어는 추첨으로 앉는다: 옮겨 갈 때와 달리 다음 판 SB·버튼 자리도 나온다
        drawn = set()
        for seed in range(40):
            table = Table(1, list("ABCDEF"), 9)
            table.next_hand()  # SB A, BB B. 다음 판 버튼 A, SB B
            table.remove("A")
            table.remove("B")
            table.draw_seat("Z", random.Random(seed))
            drawn.add(table.seats.index("Z"))
        self.assertTrue({0, 1} <= drawn)


class DeadButtonTest(unittest.TestCase):
    """TDA 데드 버튼: BB는 매 판 한 칸씩 앞으로 가고, SB·버튼은 직전 BB·SB 자리를 따른다."""

    def test_normal_rotation(self):
        table = Table(1, list("ABCDE"), 9)
        self.assertEqual(table.next_hand(), (list("ABCDE"), False))  # SB A, BB B, 버튼 E
        self.assertEqual(table.next_hand(), (list("BCDEA"), False))

    def test_big_blind_busts_gives_dead_small_blind(self):
        table = Table(1, list("ABCDE"), 9)
        table.next_hand()  # SB A, BB B
        table.remove("B")
        # B 자리(다음 판 SB)가 비어 SB가 없다. UTG였던 C가 혼자 BB, 버튼은 A.
        self.assertEqual(table.next_hand(), (list("CDEA"), True))
        self.assertEqual(table.next_hand(), (list("CDEA"), False))  # 다음 판은 SB C, BB D

    def test_small_blind_busts_gives_dead_button(self):
        table = Table(1, list("ABCDE"), 9)
        table.next_hand()  # SB A, BB B, 버튼 E
        table.remove("A")
        # 버튼은 A의 빈자리(데드 버튼)라 E가 마지막에 행동한다. SB B, BB C.
        self.assertEqual(table.next_hand(), (list("BCDE"), False))

    def test_heads_up_alternates_big_blind(self):
        table = Table(1, list("ABC"), 9)
        table.next_hand()  # SB A, BB B, 버튼 C
        table.remove("C")
        self.assertEqual(table.next_hand(), (list("AB"), False))  # BB A(B 다음 사람), 버튼·SB B
        self.assertEqual(table.next_hand(), (list("BA"), False))

    def test_moved_player_avoids_button_and_small_blind(self):
        table = Table(1, list("ABCDE"), 9)
        table.next_hand()  # SB A, BB B. 다음 판 버튼 A, SB B
        table.remove("A")
        table.remove("B")
        table.seat("Z")
        self.assertNotIn(table.seats.index("Z"), (0, 1))
        self.assertEqual(table.seats.index("Z"), 5)  # BB B 다음 빈자리 중 첫 자리
        self.assertEqual(table.next_hand(), (list("CDEZ"), True))

    def test_moved_player_between_button_and_small_blind_waits(self):
        table = Table(1, list("ABCDEF"), 9)
        for _ in range(6):
            table.next_hand()  # 마지막 판: SB F(5번), BB A(0번), 버튼 E
        table.seat("N")  # 빈자리 6~8번이 모두 다음 판 버튼 F와 SB A 사이다
        self.assertEqual(table.seats.index("N"), 6)
        self.assertEqual(table.next_hand(), (list("ABCDEF"), False))  # N은 쉬고 버튼은 F
        self.assertEqual(table.next_hand(), (list("BCDEFNA"), False))  # 버튼이 지나가면 N도 받는다


class TournamentTest(unittest.TestCase):
    def check(self, name, players, seed):
        structure = load_structure(STRUCTURES / f"{name}.toml")
        rng = random.Random(seed)
        record = []
        result = run_tournament(structure, make_bots(players, rng), rng, record=record)
        self.assertEqual(sorted(result.places.values()), list(range(1, players + 1)))
        addon = structure.get("addon")
        for hh in record:  # 베팅과 스택은 그 레벨의 가장 작은 칩 단위다(컬러업 뒤에는 커진다)
            done = addon is not None and hh.level > addon["at_level"]
            unit = chip_unit_at(structure, (hh.level - 1) * structure["level_minutes"], done)
            amounts = [int(a.split()[-1]) for a in hh.actions if " cbr " in a] + hh.starting_stacks
            self.assertTrue(all(n % unit == 0 for n in amounts), (unit, hh.actions))
        return result

    def test_every_tournament_preset(self):
        for path in sorted(STRUCTURES.glob("*.toml")):
            structure = load_structure(path)
            if structure["format"] != "tournament":
                continue
            for players in {structure["seats"], 3 * structure["seats"]}:
                with self.subTest(path.stem, players=players):
                    self.check(path.stem, players, seed=players)

    def test_reentry_and_addon_are_used(self):
        result = self.check("free-daily-rebuy-addon", 18, seed=1)
        self.assertTrue(any(n > 1 for n in result.entries.values()))
        self.assertTrue(all(n <= 3 for n in result.entries.values()))
        self.assertTrue(any(result.addons.values()))

    def test_same_seed_same_result(self):
        self.assertEqual(self.check("turbo", 9, seed=5).places, self.check("turbo", 9, seed=5).places)


class ColorUpTest(unittest.TestCase):
    def test_small_chips_leave_when_no_longer_needed(self):
        # 누수 연습: 1,000/2,000부터 남은 블라인드가 모두 500의 배수 → 100칩 제거, 3,000/6,000부터 1,000칩, 10,000/20,000부터 5,000칩
        structure = load_structure(STRUCTURES / "leak-practice.toml")
        units = [chip_unit_at(structure, i * structure["level_minutes"], False) for i in range(len(structure["levels"]))]
        self.assertEqual(units[:8], [100] * 8)
        self.assertEqual((units[8], units[12], units[17]), (500, 1000, 5000))
        # 아직 줄 수 있는 리엔트리 칩도 낼 수 있어야 한다
        daily = load_structure(STRUCTURES / "free-daily-rebuy-addon.toml")
        self.assertEqual(daily["reentry"]["chips"] % chip_unit_at(daily, 0, False), 0)

    def test_race_highest_card_one_chip_each(self):
        # 섞지 않은 덱은 위에서부터 A♠ A♥ A♦ A♣ K♠ …: a(100칩 3개)는 A♠, b(4개)는 A♣, e(2개)는 K♣가 가장 높다.
        # 작은 칩은 모두 900 → 500칩 1개 + 남은 400이 반 개 이상이라 1개 더: a와 b가 하나씩 받는다
        from types import SimpleNamespace
        no_shuffle = SimpleNamespace(shuffle=lambda deck: None)
        after, lines = chip_race({"a": 1300, "b": 2400, "e": 2200, "d": 5000}, 100, 500, no_shuffle)
        self.assertEqual(after, {"a": 1500, "b": 2500, "e": 2000, "d": 5000})
        self.assertEqual(len(lines), 3)  # 작은 칩이 없는 d는 레이스에 나오지 않는다

    def test_race_never_knocks_anyone_out(self):
        # 작은 칩 700 → 500칩 1개(남은 200은 반 개가 안 된다). a가 지면 칩이 0이 되지만 500칩 하나를 받는다
        results = {tuple(chip_race({"a": 300, "b": 1400}, 100, 500, random.Random(seed))[0].values()) for seed in range(30)}
        self.assertEqual(results, {(500, 1500), (500, 1000)})

    def test_round_up_in_light_game(self):
        # 가벼운 게임(홈게임): 칩 레이스 없이 작은 칩이 하나라도 있으면 올려 받는다. 대회 칩 총합은 그만큼 는다
        structure = load_structure(STRUCTURES / "home-game.toml")
        self.assertEqual(structure["color_up"], "round_up")
        rng = random.Random(2)
        result = run_tournament(structure, make_bots(8, rng), rng)
        self.assertGreaterEqual(result.total_chips, 8 * structure["start_chips"])


class CashTest(unittest.TestCase):
    def test_chips_are_conserved(self):
        structure = load_structure(STRUCTURES / "cash-6max.toml")
        rng = random.Random(0)
        net = run_cash(structure, make_bots(6, rng), 300, rng)
        self.assertEqual(sum(net.values()), 0)


if __name__ == "__main__":
    unittest.main()


class LineupTest(unittest.TestCase):
    def test_structure_opponents(self):
        # 게임별 상대 구성: 나를 뺀 인원이 목록 길이의 배수면 목록의 성향이 같은 수만큼 앉는다. 목록이 없으면 무작위(기본 게임)
        from bots.styles import style_of
        for name in ("leak-practice", "home-game"):
            structure = load_structure(f"simulations/structures/{name}.toml")
            specs = structure["opponents"]
            count = structure.get("players", structure["seats"]) - 1
            laps = count // len(specs)
            self.assertEqual(count, laps * len(specs))
            bots = make_bots(count, random.Random(3), specs)
            self.assertEqual(sorted(b.style.label for b in bots.values()), sorted(style_of(s).label for s in specs * laps))
        self.assertNotIn("opponents", load_structure("simulations/structures/pub-guide-freezeout.toml"))
        with self.assertRaises(ValueError):
            style_of("FISH+FIT_OR_FOLD")  # 피쉬에는 어울리지 않는 습관



class HomeGameStyleTest(unittest.TestCase):
    def test_play_range_ignores_position_and_is_not_raised(self):
        # 처음 치는 사람은 UTG에서도 K2o로 림프하지만 레이즈는 QQ+·AK로만, 조금 쳐본 사람은 두 장 모두 T 이상이어야 들어온다
        from bots.styles import BEGINNER, NOVICE, style_range
        self.assertIn("K2o", style_range(BEGINNER, "limp.call"))
        self.assertIn("J2o", style_range(BEGINNER, "vs_open.call", "EP.BB"))
        self.assertEqual(style_range(BEGINNER, "open", "UTG"), style_range(BEGINNER, "open", "BTN"))
        self.assertNotIn("K2o", style_range(BEGINNER, "open", "BTN"))
        self.assertIn("KTo", style_range(NOVICE, "limp.call"))
        self.assertNotIn("K9o", style_range(NOVICE, "limp.call"))

    def test_beginner_bluffs_with_big_chips(self):
        # 블러프는 팟 대비가 아니라 팟 이하에서 가장 큰 칩(팟 3,700이면 1,000칩) 1~3개다
        from types import SimpleNamespace
        from bots.styles import BEGINNER, StyleBot
        from dataclasses import replace
        bot = StyleBot(replace(BEGINNER, chip_bluff=1), random.Random(0))
        sizes = {bot._bluff_bet(SimpleNamespace(total_pot_amount=3700), 2467) for _ in range(50)}
        self.assertEqual(sizes, {1000, 2000, 3000})
        bot = StyleBot(replace(BEGINNER, chip_bluff=0), random.Random(0))
        self.assertEqual(bot._bluff_bet(SimpleNamespace(total_pot_amount=3700), 2467), 2467)


class ShowdownHandTest(unittest.TestCase):
    def test_made_hand_and_hole_cards_used(self):
        # 쇼다운 족보와 내 카드를 몇 장 썼는지(보드 그대로·1장·2장). 보드가 다 깔리기 전에는 표시하지 않는다
        from pokerkit import Card
        from simulations.web import made_hand
        board = list(Card.parse("AhAdKcKs7d"))
        self.assertEqual(made_hand(list(Card.parse("3c4d")), board)["text"], "A·K 투 페어 · 보드 그대로")
        made = made_hand(list(Card.parse("Qc4d")), board)
        self.assertEqual((made["text"], made["best"], made["unused"]), ("A·K 투 페어 · 1장 사용", ["Ah", "Ad", "Kc", "Ks", "Qc"], ["4d"]))
        self.assertEqual(made_hand(list(Card.parse("7c7s")), board)["text"], "7·A 풀하우스 · 2장 사용")
        self.assertIsNone(made_hand(list(Card.parse("7c7s")), board[:3]))
        self.assertEqual(made_hand(Card.parse("7c7s"), iter(board))["unused"], [])  # 게임 상태는 제너레이터로 준다
        # 보드 페어에 A 키커: A는 쓰고 4는 내린다(이미지의 A4 원 페어)
        made = made_hand(list(Card.parse("4sAs")), list(Card.parse("9cJs5s9hTh")))
        self.assertEqual((made["name"], made["best"], made["unused"]), ("9 원 페어", ["9c", "9h", "As", "Js", "Th"], ["4s"]))
        self.assertEqual(made_hand(list(Card.parse("5c9h")), list(Card.parse("Ah2d3c4sKd")))["best"], ["5c", "4s", "3c", "2d", "Ah"])

    def test_kickers_only_when_same_hand_name(self):
        # 같은 이름의 족보끼리만 승부가 갈린 키커까지 붙인다. 찹(다섯 장이 같음)이나 이름이 다르면 붙이지 않는다
        from pokerkit import Card
        from simulations.web import add_kickers, made_hand
        board = list(Card.parse("AsKs8s2s3d"))
        mades = [made_hand(list(Card.parse(h)), board) for h in ("Qs3c", "Js4d", "7c7d")]
        add_kickers(mades)
        self.assertEqual([m["name"] for m in mades], ["A 하이 플러시 (K·Q 키커)", "A 하이 플러시 (K·J 키커)", "7 원 페어"])
        board = list(Card.parse("KsQd9h4c2s"))
        mades = [made_hand(list(Card.parse(h)), board) for h in ("KhJc", "KcJd")]
        add_kickers(mades)
        self.assertEqual([m["name"] for m in mades], ["K 원 페어", "K 원 페어"])

