"""Unit tests for the follower test (synthetic input, to prove the method)."""
import random
import unittest

from ghost.follower import FollowerParams, analyse_parent
from ghost.reconstruct import Burst, ParentOrder


def burst(ts, size, side="buy", price=100.0):
    return Burst(venue="binance", symbol="BTCUSDT", side=side, start_ms=ts, end_ms=ts,
                 n_prints=1, size=size, notional=size * price, vwap=price,
                 price_min=price, price_max=price)


def parent_with(children):
    size = sum(c.size for c in children)
    return ParentOrder(venue="binance", symbol="BTCUSDT", side="buy", children=list(children),
                       start_ms=children[0].start_ms, end_ms=children[-1].start_ms,
                       total_size=size, notional=size * 100.0, vwap=100.0)


class TestFollower(unittest.TestCase):
    def test_planted_follower_is_found_at_its_lag(self):
        parent_children = [burst(10_000 + i * 300.0, 0.5) for i in range(20)]
        follower = [burst(c.start_ms + 8.0, 0.4) for c in parent_children]
        rng = random.Random(1)
        noise = [burst(10_000 + rng.uniform(0, 6000), rng.uniform(0.01, 0.05)) for _ in range(400)]
        res = analyse_parent(parent_with(parent_children), parent_children + follower + noise,
                             FollowerParams(permutations=100))
        self.assertAlmostEqual(res.match_rate, 1.0)
        self.assertAlmostEqual(res.lag_median_ms, 8.0, places=3)
        self.assertAlmostEqual(res.consistency, 1.0)
        self.assertEqual(res.verdict, "reproducing cluster found")
        self.assertLessEqual(res.p_value, 0.05)

    def test_no_follower_is_not_claimed(self):
        parent_children = [burst(10_000 + i * 300.0, 0.5) for i in range(20)]
        rng = random.Random(2)
        noise = [burst(10_000 + rng.uniform(0, 6000), rng.uniform(0.01, 0.05)) for _ in range(400)]
        res = analyse_parent(parent_with(parent_children), parent_children + noise,
                             FollowerParams(permutations=100))
        self.assertNotEqual(res.verdict, "reproducing cluster found")

    def test_size_mismatch_is_not_an_echo(self):
        parent_children = [burst(10_000 + i * 300.0, 0.5) for i in range(20)]
        # same timing, but 100x the size: a different participant, not a copy
        big = [burst(c.start_ms + 8.0, 50.0) for c in parent_children]
        res = analyse_parent(parent_with(parent_children), parent_children + big,
                             FollowerParams(permutations=50))
        self.assertEqual(res.matched, 0)


if __name__ == "__main__":
    unittest.main()
