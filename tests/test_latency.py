"""Engine 2 unit tests: clock correction, cadence, and the delay-cost resolution floor.

These run offline on synthetic tapes. They test the arithmetic and the sign conventions, not the network.
"""
import json
import os
import tempfile
import unittest

import numpy as np

from ghost.latency import delay_cost, depth_cadence_ms, mid_events, summarise_lags


def write_jsonl(path, rows):
    with open(path, "w") as fh:
        for r in rows:
            fh.write(json.dumps(r) + "\n")


def book_rows(venue="binance", symbol="BTCUSDT", steps=40, step_ms=100, drift=0.01):
    """A book whose mid drifts by `drift` every `step_ms`, both sides always present."""
    rows = [{"v": venue, "s": symbol, "k": "snapshot", "te": 0, "tl": 0.0,
             "b": [[100.0, 5.0]], "a": [[100.0 + 0.02, 5.0]]}]
    for i in range(1, steps):
        p = 100.0 + i * drift
        rows.append({"v": venue, "s": symbol, "k": "depth", "te": i * step_ms, "tl": i * step_ms,
                     "b": [[round(p, 4), 5.0]], "a": [[round(p + 0.02, 4), 5.0]]})
    return rows


class TestClockCorrection(unittest.TestCase):
    def test_offset_is_added_to_a_local_receipt_time(self):
        """A clock that reads low must have its lag raised by the offset, not lowered."""
        true_lag_ms = 10.0
        offset_ms = 25.0  # server clock ahead: this machine reads 25 ms low
        rows = [{"v": "binance", "s": "BTCUSDT", "k": "depth",
                 "te": 1_000_000, "tl": 1_000_000 + true_lag_ms - offset_ms}]
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "lag.jsonl")
            write_jsonl(path, rows)
            out = summarise_lags(path, {"binance": offset_ms})
        self.assertAlmostEqual(out["binance:depth"]["lag_p50_ms"], true_lag_ms, places=6)
        self.assertEqual(out["binance:depth"]["clock_offset_used_ms"], offset_ms)

    def test_no_offset_leaves_the_raw_difference(self):
        rows = [{"v": "bybit", "s": "BTCUSDT", "k": "trade", "te": 5_000, "tl": 5_007.5}]
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "lag.jsonl")
            write_jsonl(path, rows)
            out = summarise_lags(path, {"bybit": None})
        self.assertAlmostEqual(out["bybit:trade"]["lag_p50_ms"], 7.5, places=6)
        self.assertEqual(out["bybit:trade"]["clock_offset_used_ms"], 0.0)

    def test_cadence_is_the_median_gap_between_depth_events(self):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "d.jsonl")
            write_jsonl(path, book_rows(steps=10, step_ms=100))
            self.assertEqual(depth_cadence_ms(path), 100.0)


class TestDelayCost(unittest.TestCase):
    def test_mid_series_keeps_every_event(self):
        rows = book_rows(steps=25)
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "d.jsonl")
            write_jsonl(path, rows)
            ts, mid = mid_events(path)
        self.assertEqual(ts.size, 25)
        self.assertFalse(np.isnan(mid).any())

    def test_horizon_below_the_cadence_cannot_move_the_mid(self):
        """On a 100 ms cadence tape a 10 ms horizon must read exactly zero, and say so."""
        with tempfile.TemporaryDirectory() as td:
            dp = os.path.join(td, "d.jsonl")
            tp = os.path.join(td, "t.jsonl")
            rows = book_rows(steps=60, step_ms=100)
            write_jsonl(dp, rows)
            write_jsonl(tp, [{"v": "binance", "s": "BTCUSDT", "te": i * 100, "tl": i * 100,
                              "p": 100.0 + i * 0.01, "q": 1.0, "side": "buy"} for i in range(1, 55)])
            out = delay_cost(dp, tp)
        self.assertEqual(out["resolution_ms"], 100.0)
        self.assertEqual(out["10ms"]["median_bps"], 0.0)
        self.assertEqual(out["50ms"]["median_bps"], 0.0)

    def test_horizon_above_the_cadence_sees_the_move(self):
        with tempfile.TemporaryDirectory() as td:
            dp = os.path.join(td, "d.jsonl")
            tp = os.path.join(td, "t.jsonl")
            write_jsonl(dp, book_rows(steps=60, step_ms=100))
            write_jsonl(tp, [{"v": "binance", "s": "BTCUSDT", "te": i * 100, "tl": i * 100,
                              "p": 100.0 + i * 0.01, "q": 1.0, "side": "buy"} for i in range(1, 55)])
            out = delay_cost(dp, tp)
        # the mid drifts up, so a buyer copying these prints pays more 1000 ms later: that is a positive cost
        self.assertGreater(out["1000ms"]["median_bps"], 0.0)
        self.assertEqual(out["1000ms"]["share_in_direction"], 1.0)


if __name__ == "__main__":
    unittest.main()
