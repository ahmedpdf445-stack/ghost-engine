"""Step 1 of GHOST: turn an anonymous public tape into orders and parent orders.

Public tape (Binance aggTrade, Bybit publicTrade) gives price, size, aggressor
side and a millisecond timestamp per print. It does not give order ids or
participant ids. So reconstruction works on behaviour:

  prints -> bursts (one aggressive child order sweeping the book)
         -> parent orders (many child orders worked by one hand)

A burst is a run of same-side prints no more than `burst_gap_ms` apart. A
parent is a run of same-side bursts that keep a stable price, a stable child
size and a steady rhythm, i.e. the footprint of one order being worked rather
than independent flow.

These are reconstructions, not identifications: the grouping is evidence-based
and every rule is stated, but a group is "executions consistent with one
parent order", not "firm X".
"""
from __future__ import annotations

import statistics
from dataclasses import dataclass, field
from typing import List, Optional, Sequence

from .model import Trade


@dataclass
class Burst:
    """One aggressive child order: prints fired together in one direction."""

    venue: str
    symbol: str
    side: str
    start_ms: float
    end_ms: float
    n_prints: int
    size: float
    notional: float
    vwap: float
    price_min: float
    price_max: float
    first_index: int = 0
    last_index: int = 0

    @property
    def duration_ms(self) -> float:
        return self.end_ms - self.start_ms

    @property
    def prices_crossed(self) -> int:
        return 1 if self.price_max == self.price_min else 2


@dataclass
class ParentOrder:
    """Many child orders worked in one direction by what looks like one hand."""

    venue: str
    symbol: str
    side: str
    children: List[Burst] = field(default_factory=list)
    start_ms: float = 0.0
    end_ms: float = 0.0
    total_size: float = 0.0
    notional: float = 0.0
    vwap: float = 0.0

    @property
    def n_children(self) -> int:
        return len(self.children)

    @property
    def duration_ms(self) -> float:
        return self.end_ms - self.start_ms

    @property
    def avg_child_size(self) -> float:
        return self.total_size / self.n_children if self.children else 0.0

    @property
    def child_size_cv(self) -> float:
        sizes = [c.size for c in self.children]
        if len(sizes) < 2:
            return 0.0
        mean = statistics.fmean(sizes)
        return statistics.pstdev(sizes) / mean if mean else 0.0

    @property
    def size_cohesion(self) -> float:
        """Share of children within 2% of the median child size.

        A machine splitting one order into equal clips scores near 1.0.
        Unrelated flow that happens to line up scores low, which is why this
        is reported next to every reconstructed parent.
        """
        if len(self.children) < 2:
            return 0.0
        sizes = sorted(c.size for c in self.children)
        med = sizes[len(sizes) // 2]
        if med <= 0:
            return 0.0
        return sum(1 for c in self.children if abs(c.size / med - 1.0) <= 0.02) / len(self.children)

    @property
    def prints(self) -> int:
        return sum(c.n_prints for c in self.children)


@dataclass
class ReconstructParams:
    burst_gap_ms: float = 2.0        # prints closer than this belong to one child order
    merge_gap_ms: float = 2000.0     # max silence between children of one parent
    price_band_bps: float = 10.0     # max adverse VWAP drift of a child against the parent
    child_size_ratio_max: float = 6.0  # child size vs the running median child size
    min_children: int = 5            # fewer children is not a worked parent order
    min_duration_ms: float = 200.0   # a single sweep is not a parent order
    min_notional: float = 20_000.0   # ignore dust parents


def segment_bursts(trades: Sequence[Trade], gap_ms: float = 2.0) -> List[Burst]:
    """Group prints into child orders: same side, no gap larger than gap_ms."""
    bursts: List[Burst] = []
    cur: List[Trade] = []
    for i, t in enumerate(trades):
        if cur and (t.side != cur[-1].side or t.ts_exchange_ms - cur[-1].ts_exchange_ms > gap_ms):
            bursts.append(_make_burst(cur))
            cur = []
        cur.append(t)
    if cur:
        bursts.append(_make_burst(cur))
    # index bookkeeping for later filtering
    idx = 0
    for b in bursts:
        b.first_index = idx
        idx += b.n_prints
        b.last_index = idx - 1
    return bursts


def _make_burst(group: List[Trade]) -> Burst:
    size = sum(t.size for t in group)
    notional = sum(t.size * t.price for t in group)
    return Burst(
        venue=group[0].venue,
        symbol=group[0].symbol,
        side=group[0].side,
        start_ms=group[0].ts_exchange_ms,
        end_ms=group[-1].ts_exchange_ms,
        n_prints=len(group),
        size=size,
        notional=notional,
        vwap=notional / size if size else 0.0,
        price_min=min(t.price for t in group),
        price_max=max(t.price for t in group),
    )


def reconstruct_parents(bursts: Sequence[Burst], params: Optional[ReconstructParams] = None) -> List[ParentOrder]:
    """Merge one side's child orders into parent orders.

    Opposite-side prints belong to other participants and are simply absent
    from the sequence being merged: a parent buy order is reconstructed from
    the buy child orders alone, in time order.
    """
    p = params or ReconstructParams()
    parents: List[ParentOrder] = []
    for side in ("buy", "sell"):
        seq = [b for b in bursts if b.side == side]
        group: List[Burst] = []

        def close_group():
            nonlocal group
            if len(group) >= p.min_children:
                parent = _make_parent(group)
                if parent.duration_ms >= p.min_duration_ms and parent.notional >= p.min_notional:
                    parents.append(parent)
            group = []

        for b in seq:
            if not group:
                group = [b]
                continue
            prev = group[-1]
            gap_ok = b.start_ms - prev.end_ms <= p.merge_gap_ms
            sizes = sorted(c.size for c in group)
            med = sizes[len(sizes) // 2]
            size_ok = (med <= 0) or (1.0 / p.child_size_ratio_max <= b.size / med <= p.child_size_ratio_max)
            ref_vwap = sum(c.notional for c in group) / sum(c.size for c in group)
            band = p.price_band_bps / 10_000.0
            if side == "buy":
                price_ok = b.vwap >= ref_vwap * (1.0 - band)
            else:
                price_ok = b.vwap <= ref_vwap * (1.0 + band)
            if gap_ok and size_ok and price_ok:
                group.append(b)
            else:
                close_group()
                group = [b]
        close_group()
    parents.sort(key=lambda x: x.start_ms)
    return parents


def _make_parent(children: List[Burst]) -> ParentOrder:
    size = sum(c.size for c in children)
    notional = sum(c.notional for c in children)
    return ParentOrder(
        venue=children[0].venue,
        symbol=children[0].symbol,
        side=children[0].side,
        children=list(children),
        start_ms=children[0].start_ms,
        end_ms=children[-1].end_ms,
        total_size=size,
        notional=notional,
        vwap=notional / size if size else 0.0,
    )


def describe_parent(p: ParentOrder) -> dict:
    return {
        "venue": p.venue,
        "symbol": p.symbol,
        "side": p.side,
        "children": p.n_children,
        "prints": p.prints,
        "window_ms": round(p.duration_ms, 1),
        "start_ms": int(p.start_ms),
        "end_ms": int(p.end_ms),
        "total_size": round(p.total_size, 6),
        "notional_usd": round(p.notional, 2),
        "vwap": round(p.vwap, 4),
        "avg_child_size": round(p.avg_child_size, 6),
        "child_size_cv": round(p.child_size_cv, 3),
        "size_cohesion": round(p.size_cohesion, 3),
    }
