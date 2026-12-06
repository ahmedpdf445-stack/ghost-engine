"""Unit tests for child-order and parent-order reconstruction (synthetic input)."""
import unittest

from ghost.model import Trade
from ghost.reconstruct import ReconstructParams, reconstruct_parents, segment_bursts


def trade(ts, size, side="buy", price=100.0, venue="binance", symbol="BTCUSDT"):
    return Trade(venue=venue, symbol=symbol, ts_exchange_ms=ts, ts_local_ms=ts + 1.0,
                 price=price, size=size, side=side, trade_id=str(ts))


class TestBursts(unittest.TestCase):
    def test_prints_in_one_millisecond_are_one_child(self):
        trades = [trade(1000 + i * 0.2, 0.1) for i in range(5)]
        bursts = segment_bursts(trades, gap_ms=2.0)
        self.assertEqual(len(bursts), 1)
        self.assertAlmostEqual(bursts[0].size, 0.5)

    def test_side_change_starts_a_new_child(self):
        trades = [trade(1000, 0.1, "buy"), trade(1000.5, 0.1, "sell")]
        self.assertEqual(len(segment_bursts(trades, gap_ms=2.0)), 2)

    def test_long_gap_starts_a_new_child(self):
        trades = [trade(1000, 0.1), trade(1200, 0.1)]
        self.assertEqual(len(segment_bursts(trades, gap_ms=2.0)), 2)


class TestParents(unittest.TestCase):
    def _worked_order(self, n=10, clip=0.5, spacing=300.0, start=10_000.0):
        out = []
        for i in range(n):
            t = start + i * spacing
            out.append(trade(t, clip, "buy", 100.0 + i * 0.001))
            out.append(trade(t + 40.0, 0.02, "sell", 100.0))  # other people's flow in between
        return out

    def test_parent_is_reassembled_across_other_flow(self):
        bursts = segment_bursts(self._worked_order(), gap_ms=2.0)
        parents = reconstruct_parents(bursts, ReconstructParams(min_children=5, min_notional=10))
        buys = [x for x in parents if x.side == "buy"]
        self.assertEqual(len(buys), 1)
        self.assertEqual(buys[0].n_children, 10)
        self.assertAlmostEqual(buys[0].total_size, 5.0, places=6)

    def test_single_sweep_is_not_a_parent(self):
        trades = [trade(10_000 + i * 0.1, 0.05) for i in range(20)]
        bursts = segment_bursts(trades, gap_ms=2.0)
        parents = reconstruct_parents(bursts, ReconstructParams(min_children=5, min_notional=1))
        self.assertEqual(parents, [])

    def test_size_outlier_breaks_the_parent(self):
        trades = [trade(10_000 + i * 300.0, 0.5) for i in range(6)]
        trades.append(trade(10_000 + 6 * 300.0, 50.0))  # 100x the median clip
        bursts = segment_bursts(trades, gap_ms=2.0)
        parents = reconstruct_parents(bursts, ReconstructParams(min_children=5, min_notional=1))
        self.assertTrue(all(p.n_children <= 6 for p in parents))


if __name__ == "__main__":
    unittest.main()
