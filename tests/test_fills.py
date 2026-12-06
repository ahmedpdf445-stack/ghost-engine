"""Ingestion tests: the validator must accept clean files and refuse to guess."""
import csv
import json
import os
import tempfile
import unittest

from ghost.fills import load


def write_csv(rows, header=None):
    fd, path = tempfile.mkstemp(suffix=".csv")
    os.close(fd)
    header = header or ["order_id", "parent_order_id", "timestamp", "side", "price", "size", "venue", "symbol"]
    with open(path, "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(header)
        w.writerows(rows)
    return path


class TestIngest(unittest.TestCase):
    def test_clean_csv_is_accepted(self):
        path = write_csv([["o1", "p1", "2026-12-06T11:00:00.100Z", "buy", "45000", "0.5", "binance", "BTCUSDT"],
                          ["o2", "p1", "2026-12-06T11:00:00.400Z", "buy", "45000", "0.5", "binance", "BTCUSDT"]])
        r = load(path)
        self.assertTrue(r.ok)
        self.assertEqual(r.rows_valid, 2)
        self.assertEqual(r.fills[0].side, "buy")

    def test_missing_required_column_is_refused(self):
        path = write_csv([["o1", "2026-12-06T11:00:00Z", "buy", "45000", "0.5", "binance"]],
                         header=["order_id", "timestamp", "side", "price", "size", "venue"])
        r = load(path)
        self.assertFalse(r.ok)
        self.assertIn("symbol", " ".join(r.errors))

    def test_bad_side_is_an_error_not_a_guess(self):
        path = write_csv([["o1", "p1", "2026-12-06T11:00:00Z", "long", "45000", "0.5", "binance", "BTCUSDT"]])
        r = load(path)
        self.assertFalse(r.ok)
        self.assertIn("not buy/sell", r.errors[0])

    def test_epoch_seconds_and_millis_both_parse(self):
        path = write_csv([["o1", "p1", "1796600000", "buy", "45000", "0.5", "binance", "BTCUSDT"],
                          ["o2", "p1", "1796600000500", "buy", "45000", "0.5", "binance", "BTCUSDT"]])
        r = load(path)
        self.assertTrue(r.ok)
        self.assertAlmostEqual(r.fills[0].ts_ms, 1796600000000.0)

    def test_second_granularity_is_flagged(self):
        path = write_csv([["o1", "p1", "2026-12-06T11:00:00Z", "buy", "45000", "0.5", "binance", "BTCUSDT"],
                          ["o2", "p1", "2026-12-06T11:00:01Z", "buy", "45000", "0.5", "binance", "BTCUSDT"]])
        r = load(path)
        self.assertTrue(r.ok)
        self.assertTrue(any("sub-second" in w for w in r.warnings))

    def test_json_executions_are_accepted(self):
        fd, path = tempfile.mkstemp(suffix=".json")
        os.close(fd)
        with open(path, "w") as fh:
            json.dump({"executions": [
                {"order_id": "o1", "parent_order_id": "p1", "timestamp": 1796600000100, "side": "Sell",
                 "price": 45000, "size": 0.5, "venue": "bybit", "symbol": "btcusdt"}]}, fh)
        r = load(path)
        self.assertTrue(r.ok)
        self.assertEqual(r.fills[0].side, "sell")
        self.assertEqual(r.fills[0].symbol, "BTCUSDT")

    def test_zero_price_is_refused(self):
        path = write_csv([["o1", "p1", "2026-12-06T11:00:00Z", "buy", "0", "0.5", "binance", "BTCUSDT"]])
        r = load(path)
        self.assertFalse(r.ok)


if __name__ == "__main__":
    unittest.main()
