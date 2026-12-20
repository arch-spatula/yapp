import random
import unittest
from pathlib import Path

from bots.styles import chen_score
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
    def test_names_hide_styles_and_styles_are_mixed(self):
        bots = make_bots(35, random.Random(0))  # 4테이블(36명)에서 나를 뺀 수
        self.assertEqual(len(set(bots)), 35)
        self.assertFalse(any(style in name for name in bots for style in ("TAG", "LAG", "STATION", "NIT")))
        bots = make_bots(8, random.Random(0))
        styles = [bot.style.name for bot in bots.values()]
        self.assertEqual(sorted(styles), sorted(["TAG", "LAG", "STATION", "NIT"] * 2))
        other = [bot.style.name for bot in make_bots(8, random.Random(1)).values()]
        self.assertNotEqual(styles, other, "이름 순서로 성향을 짐작할 수 없어야 한다")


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
