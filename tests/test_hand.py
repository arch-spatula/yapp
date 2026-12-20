import io
import random
import unittest

from pokerkit import AntePosting, HandHistory

from bots.random_bot import RandomBot
from simulations.hand import CHIP_UNIT, chip_divmod, play_hand, record_path


def random_hand(seed, players=6, ante=0):
    rng = random.Random(seed)
    return play_hand([RandomBot(rng) for _ in range(players)], (20000,) * players, 100, 200, ante, rng)


class PlayHandTest(unittest.TestCase):
    def test_phh_round_trip_reproduces_result(self):
        for seed in range(200):
            final, hh = random_hand(seed, players=2 + seed % 8, ante=200 * (seed % 2))

            fp = io.BytesIO()
            hh.dump(fp)
            fp.seek(0)
            *_, replayed = HandHistory.load(fp, divmod=chip_divmod)

            self.assertFalse(final.status)
            self.assertEqual(sum(final.stacks), sum(final.starting_stacks))
            self.assertEqual(replayed.stacks, final.stacks)
            self.assertEqual(replayed.payoffs, final.payoffs)

    def test_same_seed_same_hand(self):
        self.assertEqual(random_hand(3)[1].dumps(), random_hand(3)[1].dumps())

    def test_bb_posts_ante(self):
        for players in (2, 6):
            final, _ = random_hand(0, players=players, ante=200)
            antes = [(op.player_index, op.amount) for op in final.operations if isinstance(op, AntePosting)]
            bb_index = 0 if players == 2 else 1  # 헤즈업은 버튼이 SB라 0번이 BB
            self.assertEqual(antes, [(bb_index, 200)])

    def test_record_path_has_timestamp(self):
        path = record_path("simulations/structures/turbo.toml", 3)
        self.assertEqual(path.parent.name, "records")
        self.assertRegex(path.name, r"^turbo-3-\d{8}-\d{6}\.phhs$")  # 같은 구조·시드로 다시 쳐도 덮어쓰지 않는다

    def test_dead_small_blind(self):
        # SB 자리가 비면 0번이 BB와 BB 앤티만 내고, 프리플랍은 1번부터, BB가 마지막에 행동한다.
        rng = random.Random(0)
        bots = [RandomBot(rng) for _ in range(4)]
        final, hh = play_hand(bots, [20000] * 4, 100, 200, 200, rng, dead_sb=True)
        antes = [(op.player_index, op.amount) for op in final.operations if isinstance(op, AntePosting)]
        self.assertEqual(antes, [(0, 200)])
        self.assertEqual(list(final.blinds_or_straddles), [200, 0, 0, 0])
        self.assertEqual(sum(final.stacks), 80000)
        *_, replayed = HandHistory.loads(hh.dumps(), divmod=chip_divmod)
        self.assertEqual(replayed.stacks, final.stacks)
