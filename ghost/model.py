"""Normalised market-data model shared by every venue connector and engine."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional, Tuple

Level = Tuple[float, float]  # (price, size)


@dataclass
class DepthEvent:
    """One order-book update, venue-neutral.

    kind='snapshot' carries the whole book (or the venue's full depth window).
    kind='delta' carries only changed levels; size 0.0 removes a level.
    ts_exchange_ms is the venue's own timestamp for the event.
    ts_local_ms is the moment this process received it, same clock domain
    (ms since the Unix epoch), so the difference is the feed delay.
    """

    venue: str
    symbol: str
    kind: str
    ts_exchange_ms: int
    ts_local_ms: float
    seq: int = 0
    bids: List[Level] = field(default_factory=list)
    asks: List[Level] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "v": self.venue,
            "s": self.symbol,
            "k": self.kind,
            "te": self.ts_exchange_ms,
            "tl": round(self.ts_local_ms, 3),
            "seq": self.seq,
            "b": [[p, q] for p, q in self.bids],
            "a": [[p, q] for p, q in self.asks],
        }

    @classmethod
    def from_dict(cls, d: dict) -> "DepthEvent":
        return cls(
            venue=d["v"],
            symbol=d["s"],
            kind=d["k"],
            ts_exchange_ms=int(d["te"]),
            ts_local_ms=float(d["tl"]),
            seq=int(d.get("seq", 0)),
            bids=[(float(p), float(q)) for p, q in d.get("b", [])],
            asks=[(float(p), float(q)) for p, q in d.get("a", [])],
        )


@dataclass
class Trade:
    """One executed print from the public tape.

    side is the aggressor: 'buy' means a market buy lifted an offer.
    Public tape carries no participant identity on Binance or Bybit; the
    fingerprint engine works on observable behaviour only.
    """

    venue: str
    symbol: str
    ts_exchange_ms: int
    ts_local_ms: float
    price: float
    size: float
    side: str
    trade_id: str = ""

    @property
    def notional(self) -> float:
        return self.price * self.size

    def as_dict(self) -> dict:
        return {
            "v": self.venue,
            "s": self.symbol,
            "te": self.ts_exchange_ms,
            "tl": round(self.ts_local_ms, 3),
            "p": self.price,
            "q": self.size,
            "side": self.side,
            "id": self.trade_id,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "Trade":
        return cls(
            venue=d["v"],
            symbol=d["s"],
            ts_exchange_ms=int(d["te"]),
            ts_local_ms=float(d["tl"]),
            price=float(d["p"]),
            size=float(d["q"]),
            side=d["side"],
            trade_id=str(d.get("id", "")),
        )
