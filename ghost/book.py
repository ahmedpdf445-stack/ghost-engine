"""In-memory L2 order book built from normalised depth events."""
from __future__ import annotations

from typing import Dict, List, Optional, Tuple

from .model import DepthEvent, Level

Change = Tuple[str, float, float, float]  # (side, price, old_size, new_size)


class OrderBook:
    """Price-level book with change reporting.

    apply() returns the list of level changes it made, which is what the
    manipulation engine needs to measure how long an order sat in the book
    and whether it was removed without trading.
    """

    def __init__(self, venue: str, symbol: str, max_levels: int = 5000):
        self.venue = venue
        self.symbol = symbol
        self.bids: Dict[float, float] = {}
        self.asks: Dict[float, float] = {}
        self.max_levels = max_levels
        self.last_exchange_ms = 0
        self.last_local_ms = 0.0
        self.seq = 0
        self.depth_events = 0
        self.snapshots = 0
        self.resets = 0
        self.crossed_updates = 0

    # -- ingestion ---------------------------------------------------------
    def apply(self, ev: DepthEvent) -> List[Change]:
        changes: List[Change] = []
        if ev.kind == "snapshot":
            if self.bids or self.asks:
                self.resets += 1
            self.bids.clear()
            self.asks.clear()
            for price, size in ev.bids:
                if size > 0:
                    self.bids[price] = size
                    changes.append(("bid", price, 0.0, size))
            for price, size in ev.asks:
                if size > 0:
                    self.asks[price] = size
                    changes.append(("ask", price, 0.0, size))
            self.snapshots += 1
        else:
            for price, size in ev.bids:
                old = self.bids.get(price, 0.0)
                if size == 0.0:
                    if old:
                        del self.bids[price]
                        changes.append(("bid", price, old, 0.0))
                elif size != old:
                    self.bids[price] = size
                    changes.append(("bid", price, old, size))
            for price, size in ev.asks:
                old = self.asks.get(price, 0.0)
                if size == 0.0:
                    if old:
                        del self.asks[price]
                        changes.append(("ask", price, old, 0.0))
                elif size != old:
                    self.asks[price] = size
                    changes.append(("ask", price, old, size))
        self.depth_events += 1
        self.last_exchange_ms = ev.ts_exchange_ms
        self.last_local_ms = ev.ts_local_ms
        self.seq = ev.seq or self.seq
        return changes

    # -- state -------------------------------------------------------------
    def best_bid(self) -> Optional[Level]:
        if not self.bids:
            return None
        price = max(self.bids)
        return price, self.bids[price]

    def best_ask(self) -> Optional[Level]:
        if not self.asks:
            return None
        price = min(self.asks)
        return price, self.asks[price]

    def mid(self) -> Optional[float]:
        bb, ba = self.best_bid(), self.best_ask()
        if not bb or not ba:
            return None
        return (bb[0] + ba[0]) / 2.0

    def spread_bps(self) -> Optional[float]:
        bb, ba = self.best_bid(), self.best_ask()
        mid = self.mid()
        if not bb or not ba or not mid:
            return None
        return (ba[0] - bb[0]) / mid * 10_000.0

    def top(self, n: int = 10) -> Tuple[List[Level], List[Level]]:
        bids = sorted(self.bids.items(), key=lambda kv: -kv[0])[:n]
        asks = sorted(self.asks.items(), key=lambda kv: kv[0])[:n]
        return bids, asks

    def notional_within(self, side: str, bps: float) -> float:
        """Quote notional resting within `bps` of the touch on one side."""
        mid = self.mid()
        if mid is None:
            return 0.0
        band = mid * bps / 10_000.0
        if side == "bid":
            bb = self.best_bid()
            if not bb:
                return 0.0
            floor = bb[0] - band
            return sum(p * q for p, q in self.bids.items() if p >= floor)
        ba = self.best_ask()
        if not ba:
            return 0.0
        ceil = ba[0] + band
        return sum(p * q for p, q in self.asks.items() if p <= ceil)

    def imbalance(self, bps: float = 10.0) -> Optional[float]:
        """(bid notional - ask notional) / total, inside a band around the touch.

        +1.0 is all bid, -1.0 is all ask, 0.0 is balanced.
        """
        bid_n = self.notional_within("bid", bps)
        ask_n = self.notional_within("ask", bps)
        total = bid_n + ask_n
        if total <= 0:
            return None
        return (bid_n - ask_n) / total
