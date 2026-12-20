import random
import unittest
from collections import Counter
from pathlib import Path

from bots.styles import STYLES, chen_score
from pokerkit import Card
from simulations.cash import run_cash
from simulations.hand import CHIP_UNIT
from simulations.tournament import Table, balance, level_at, load_structure, make_bots, run_tournament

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
        words = [w for s in STYLES for w in (s.name, s.label)]
        self.assertFalse(any(w in name for name in bots for w in words))

    def test_styles_follow_field_weights(self):
        counts = Counter(bot.style.name for seed in range(400) for bot in make_bots(9, random.Random(seed)).values())
        total = sum(counts.values())
        weights = {s.name: s.weight / sum(x.weight for x in STYLES) for s in STYLES}
        for name, weight in weights.items():
            self.assertAlmostEqual(counts[name] / total, weight, delta=0.02, msg=name)


class LevelTest(unittest.TestCase):
    def test_levels_follow_structure_then_double(self):
        s = {"level_minutes": 10, "levels": [[100, 200, 0], [200, 400, 50]]}
        self.assertEqual(level_at(s, 0), (1, 100, 200, 0))
        self.assertEqual(level_at(s, 5), (2, 200, 400, 50))
        self.assertEqual(level_at(s, 10), (3, 400, 800, 100))


class BalanceTest(unittest.TestCase):
    def test_merges_and_evens_tables(self):
        tables = [Table(1, list("abcdefghi")), Table(2, list("jk")), Table(3, list("lmn"))]
        balance(tables, 9)
        self.assertEqual(sorted(len(t.seats) for t in tables), [7, 7])
        self.assertEqual(sorted(sum((t.seats for t in tables), [])), list("abcdefghijklmn"))

    def test_button_stays_after_player_joins(self):
        table = Table(1, list("abc"))  # 첫 판 버튼은 c
        table.move_button()
        self.assertEqual(table.order()[-1], "a")
        table.seats.append("e")  # balance가 옮겨 온 사람은 끝에 앉는다
        self.assertEqual(table.order(), list("bcea"))  # 버튼은 그대로 a, 새로 온 e는 블라인드 다음


class TournamentTest(unittest.TestCase):
    def check(self, name, players, seed):
        structure = load_structure(STRUCTURES / f"{name}.toml")
        rng = random.Random(seed)
        record = []
        result = run_tournament(structure, make_bots(players, rng), rng, record=record)
        self.assertEqual(sorted(result.places.values()), list(range(1, players + 1)))
        for hh in record:
            amounts = [int(a.split()[-1]) for a in hh.actions if " cbr " in a] + hh.starting_stacks
            self.assertTrue(all(n % CHIP_UNIT == 0 for n in amounts), hh.actions)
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


class CashTest(unittest.TestCase):
    def test_chips_are_conserved(self):
        structure = load_structure(STRUCTURES / "cash-6max.toml")
        rng = random.Random(0)
        net = run_cash(structure, make_bots(6, rng), 300, rng)
        self.assertEqual(sum(net.values()), 0)


if __name__ == "__main__":
    unittest.main()
