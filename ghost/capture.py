"""Multi-symbol, multi-venue public market-data capture.

    python -m ghost.capture --seconds 120 --out data/live

Writes one depth file and one trade file per (venue, symbol), appending, so
several captures in a row build one dataset. Every capture appends a record to
manifests.jsonl with what it received.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import threading
import time
from datetime import datetime, timezone

from .book import OrderBook
from .feed import DEPTH_FEEDS, TRADE_FEEDS
from .record import JsonlRecorder

log = logging.getLogger("ghost.capture")


class StreamRecorder:
    def __init__(self, venue: str, symbol: str, out_dir: str):
        self.venue = venue
        self.symbol = symbol
        self.book = OrderBook(venue, symbol)
        self.depth_feed = DEPTH_FEEDS[venue](symbol)
        self.trade_feed = TRADE_FEEDS[venue](symbol)
        self.depth_rec = JsonlRecorder(os.path.join(out_dir, f"{venue}_{symbol}_depth.jsonl"))
        self.trade_rec = JsonlRecorder(os.path.join(out_dir, f"{venue}_{symbol}_trades.jsonl"))
        self.stop = threading.Event()
        self.threads = []
        self.errors: list[str] = []
        self.t_first_trade = 0.0
        self.t_last_trade = 0.0

    def _depth_loop(self):
        try:
            for ev in self.depth_feed.stream():
                if self.stop.is_set():
                    break
                self.book.apply(ev)
                self.depth_rec.write(ev.as_dict())
        except Exception as exc:  # noqa: BLE001
            self.errors.append(f"depth {type(exc).__name__}: {exc}")

    def _trade_loop(self):
        try:
            for tr in self.trade_feed.stream():
                if self.stop.is_set():
                    break
                if not self.t_first_trade:
                    self.t_first_trade = tr.ts_local_ms
                self.t_last_trade = tr.ts_local_ms
                self.trade_rec.write(tr.as_dict())
        except Exception as exc:  # noqa: BLE001
            self.errors.append(f"trade {type(exc).__name__}: {exc}")

    def start(self):
        for fn in (self._depth_loop, self._trade_loop):
            t = threading.Thread(target=fn, daemon=True)
            t.start()
            self.threads.append(t)

    def stop_and_close(self) -> dict:
        self.stop.set()
        for t in self.threads:
            t.join(timeout=5)
        self.depth_rec.close()
        self.trade_rec.close()
        bb, ba = self.book.best_bid(), self.book.best_ask()
        return {
            "venue": self.venue,
            "symbol": self.symbol,
            "trades": self.trade_rec.count,
            "depth_events": self.depth_rec.count,
            "snapshots": self.book.snapshots,
            "bid_levels": len(self.book.bids),
            "ask_levels": len(self.book.asks),
            "best_bid": bb[0] if bb else None,
            "best_ask": ba[0] if ba else None,
            "last_update_id": self.book.seq,
            "feed_errors": self.depth_feed.errors + self.trade_feed.errors,
            "reconnects": self.depth_feed.reconnects + self.trade_feed.reconnects,
            "last_error": self.depth_feed.last_error or self.trade_feed.last_error,
            "worker_errors": self.errors,
            "first_trade_ms": self.t_first_trade or None,
            "last_trade_ms": self.t_last_trade or None,
        }


def capture(symbols, venues, seconds: int, out_dir: str, verbose: bool = True) -> dict:
    os.makedirs(out_dir, exist_ok=True)
    recs = [StreamRecorder(v, s, out_dir) for v in venues for s in symbols]
    started = time.time()
    for r in recs:
        r.start()
    log.info("capturing %s from %s for %ss", ",".join(symbols), ",".join(venues), seconds)
    try:
        while time.time() - started < seconds:
            time.sleep(min(15.0, max(1.0, seconds - (time.time() - started))))
            if verbose:
                log.info("trades: %s", " ".join(f"{r.venue[:2]}/{r.symbol[:3]}={r.trade_rec.count}" for r in recs))
    finally:
        row = {
            "capture_started_utc": datetime.fromtimestamp(started, timezone.utc).isoformat(),
            "capture_ended_utc": datetime.now(timezone.utc).isoformat(),
            "duration_s": round(time.time() - started, 1),
            "streams": [r.stop_and_close() for r in recs],
        }
        with open(os.path.join(out_dir, "manifests.jsonl"), "a", encoding="utf-8") as fh:
            fh.write(json.dumps(row) + "\n")
    return row


def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument("--symbols", default="BTCUSDT,ETHUSDT,SOLUSDT")
    p.add_argument("--venues", default="binance,bybit")
    p.add_argument("--seconds", type=int, default=120)
    p.add_argument("--out", default="data/live")
    p.add_argument("--quiet", action="store_true")
    a = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    row = capture(
        [s.strip() for s in a.symbols.split(",") if s.strip()],
        [v.strip() for v in a.venues.split(",") if v.strip()],
        a.seconds, a.out, verbose=not a.quiet,
    )
    print(json.dumps(row, indent=2))


if __name__ == "__main__":
    main()
