"""Engine 3 unit tests: the empty case, and the report shape every count must ship with.

Engine 3's thresholds are derived per tape, so its unit-testable invariants are the degenerate ones: a tape
with no large quote must return zeros and a null share rather than dividing by zero, and every count must
carry the base rate and the follow-the-quote test beside it. The detector itself is verified against the real
Dec 6 capture (docs/MANIPULATION.md), which is where its numbers come from.
"""
import json
import os
import tempfile
import unittest

from ghost.manipulation import detect

T0 = 1_700_000_000_000
STEP = 100
BIG = 100.0100
BIRTH, DEATH, TRADE_AT = 25, 35, 30


def base_book():
    bids = [[round(100.0 - i * 0.0002, 4), 1.0] for i in range(100)]
    asks = [[round(100.0002 + i * 0.0002, 4), 1.0] for i in range(100)]
    return bids, asks


def tape(traded):
    bids, asks = base_book()
    rows = [{"v": "t", "s": "SYN", "k": "snapshot", "te": T0, "tl": T0, "b": bids, "a": asks}]
    for i in range(1, 41):
        te = T0 + i * STEP
        b, a = [], []
        if i == BIRTH:
            a = [[BIG, 1000.0]]
        elif i == DEATH:
            a = [[BIG, 0.0]]
        else:
            # a small refresh keeps the tape alive without changing the book
            a = [[100.0002, 1.0]]
        rows.append({"v": "t", "s": "SYN", "k": "depth", "te": te, "tl": te, "b": b, "a": a})
    trades = [{"v": "t", "s": "SYN", "te": T0 + i * STEP, "tl": T0 + i * STEP,
               "p": 100.0002, "q": 0.1, "side": "buy"} for i in range(2, 40, 5)]
    if traded:
        # the big ask is lifted in full: a real order, not a spoof
        trades.append({"v": "t", "s": "SYN", "te": T0 + TRADE_AT * STEP, "tl": T0 + TRADE_AT * STEP,
                       "p": BIG, "q": 1000.0, "side": "buy"})
    return rows, trades


class TestQuoteLifecycle(unittest.TestCase):
    def run_case(self, traded):
        depth, trades = tape(traded)
        with tempfile.TemporaryDirectory() as td:
            dp, tp = os.path.join(td, "d.jsonl"), os.path.join(td, "t.jsonl")
            with open(dp, "w") as fh:
                for r in depth:
                    fh.write(json.dumps(r) + "\n")
            with open(tp, "w") as fh:
                for r in trades:
                    fh.write(json.dumps(r) + "\n")
            return detect("t", "SYN", dp, tp)

    def test_empty_case_returns_zeros_and_a_null_share(self):
        """A tape with no large quote must not divide by zero or invent a base rate."""
        r = self.run_case(traded=False)
        self.assertEqual(r["counts"]["large_quotes"], 0)
        self.assertIsNone(r["base_rate"]["share_of_large_quotes_fleeting"])
        self.assertEqual(r["notional_flagged_usd"], 0.0)

    def test_report_carries_the_base_rate_next_to_the_count(self):
        """Every count ships with the tape's own base rate, and the follow test is present or null."""
        r = self.run_case(traded=False)
        for key in ("thresholds", "base_rate", "counts", "notional_flagged_usd", "did_book_follow"):
            self.assertIn(key, r)
        self.assertIn("share_of_large_quotes_fleeting", r["base_rate"])


if __name__ == "__main__":
    unittest.main()
