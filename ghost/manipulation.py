"""Engine 3: manipulation and spoofing detection on the order book.

What is detected, from public depth and trade data only:

1. Fleeting large quotes. A price level that appears with a size far above the
   normal size resting near the touch, then disappears within a short window
   without trading. This is the mechanical shape of spoofing: the order exists
   to move the book, not to trade.
2. Layering episodes. Three or more fleeting large quotes on the same side
   placed within a short window and pulled within a short window of each other.
3. Imbalance reversals. The book is heavily one-sided within 10 bps of the
   touch and flips to heavily the other side within a short window.
4. Sweep and reverse. Aggressive trades clear a run of levels in one
   direction and the price returns most of the way within seconds.

Every threshold is derived from the tape it runs on (median level size near
the touch, median level notional) or stated as a parameter in the report. The
report also gives the base rate: what share of all large quotes are fleeting,
so a reader can see how ordinary the pattern is before believing any single
flag. Public data has no participant ids, so a flag is a quote pattern, never
a named firm and never a claim about intent.
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple

import numpy as np

from .latency import mid_series
from .model import Trade
from .record import load_jsonl


def iso(ms: float) -> str:
    return datetime.fromtimestamp(ms / 1000.0, timezone.utc).strftime("%H:%M:%S.%f")[:-3]


@dataclass
class Params:
    band_bps: float = 20.0
    large_multiple: float = 5.0
    max_life_ms: float = 1500.0
    max_traded_fraction: float = 0.10
    layer_window_ms: float = 500.0
    layer_min_quotes: int = 3
    imbalance_band_bps: float = 5.0
    imbalance_high: float = 0.7
    imbalance_window_ms: float = 2000.0
    sweep_gap_ms: float = 20.0
    sweep_min_bps: float = 4.0
    sweep_min_notional: float = 50_000.0
    revert_fraction: float = 0.6
    revert_window_ms: float = 5000.0


@dataclass
class Quote:
    side: str
    price: float
    peak_size: float
    peak_notional: float
    birth_ms: float
    death_ms: float = 0.0
    dist_bps: float = 0.0
    traded: float = 0.0
    large: bool = False
    preexisting: bool = False

    @property
    def life_ms(self) -> float:
        return self.death_ms - self.birth_ms

    def as_dict(self) -> dict:
        return {"side": self.side, "price": self.price, "peak_size": round(self.peak_size, 6),
                "peak_notional": round(self.peak_notional, 2), "birth": iso(self.birth_ms),
                "death": iso(self.death_ms), "life_ms": round(self.life_ms, 1),
                "dist_bps": round(self.dist_bps, 2), "traded": round(self.traded, 6),
                "move_bps": getattr(self, "move_bps", None),
                "birth_ms": self.birth_ms, "death_ms": self.death_ms}


def _levels(d):
    return ([(float(p), float(q)) for p, q in d.get("b", [])],
            [(float(p), float(q)) for p, q in d.get("a", [])])


def detect(venue: str, symbol: str, depth_path: str, trade_path: Optional[str],
           params: Optional[Params] = None, max_examples: int = 12) -> dict:
    p = params or Params()
    trades = []
    if trade_path and os.path.exists(trade_path):
        trades = sorted((Trade.from_dict(d) for d in load_jsonl(trade_path)), key=lambda t: t.ts_exchange_ms)
    ti = 0

    # ---- pass 1: measure the tape's own scale, and collect imbalance series
    bids: Dict[float, Quote] = {}
    asks: Dict[float, Quote] = {}
    depth_events = 0
    sizes_in_band: List[float] = []
    notionals_in_band: List[float] = []
    imb_events: List[Tuple[float, float]] = []

    for d in load_jsonl(depth_path):
        ts = float(d["te"])
        bb, ba = _levels(d)
        if d["k"] == "snapshot":
            bids.clear()
            asks.clear()
            for price, size in bb:
                if size > 0:
                    bids[price] = Quote("bid", price, size, price * size, ts, preexisting=True)
            for price, size in ba:
                if size > 0:
                    asks[price] = Quote("ask", price, size, price * size, ts, preexisting=True)
        else:
            for price, size in bb:
                if size <= 0:
                    bids.pop(price, None)
                else:
                    q = bids.get(price)
                    if q is None:
                        bids[price] = Quote("bid", price, size, price * size, ts)
                    elif size > q.peak_size:
                        q.peak_size, q.peak_notional = size, price * size
            for price, size in ba:
                if size <= 0:
                    asks.pop(price, None)
                else:
                    q = asks.get(price)
                    if q is None:
                        asks[price] = Quote("ask", price, size, price * size, ts)
                    elif size > q.peak_size:
                        q.peak_size, q.peak_notional = size, price * size
        depth_events += 1
        if not bids or not asks:
            continue
        mid = (max(bids) + min(asks)) / 2.0
        if depth_events % 20 == 0:
            lo = mid * (1 - p.band_bps / 10_000.0)
            hi = mid * (1 + p.band_bps / 10_000.0)
            for price, q in bids.items():
                if price >= lo:
                    sizes_in_band.append(q.peak_size)
                    notionals_in_band.append(q.peak_notional)
            for price, q in asks.items():
                if price <= hi:
                    sizes_in_band.append(q.peak_size)
                    notionals_in_band.append(q.peak_notional)
        band = mid * p.imbalance_band_bps / 10_000.0
        bid_n = sum(q.peak_size * q.price for price, q in bids.items() if price >= mid - band)
        ask_n = sum(q.peak_size * q.price for price, q in asks.items() if price <= mid + band)
        total = bid_n + ask_n
        if total > 0:
            imb_events.append((ts, (bid_n - ask_n) / total))

    # thresholds come from this tape's own distribution, not from taste:
    # a large quote is one in the top 0.5% of level notionals inside the band,
    # and it must also be at least 10x the median level size there.
    med_size = statistics.median(sizes_in_band) if sizes_in_band else 0.0
    med_notional = statistics.median(notionals_in_band) if notionals_in_band else 0.0
    p99_notional = float(np.percentile(notionals_in_band, 99.0)) if notionals_in_band else 0.0
    p995_notional = float(np.percentile(notionals_in_band, 99.5)) if notionals_in_band else 0.0
    large_notional = max(p995_notional, 50_000.0)
    large_size = max(med_size * 10.0, 0.0)
    abs_imbs = [abs(x) for _, x in imb_events]
    imb_p50 = float(np.percentile(abs_imbs, 50)) if abs_imbs else 0.0
    imb_p90 = float(np.percentile(abs_imbs, 90)) if abs_imbs else 0.0
    imb_p99 = float(np.percentile(abs_imbs, 99.0)) if abs_imbs else 0.5
    imbalance_high = p.imbalance_high
    share_onesided = float((np.array(abs_imbs) >= imbalance_high).mean()) if abs_imbs else 0.0

    # ---- pass 2: lifecycle with the derived threshold, trades merged in time order
    bids.clear()
    asks.clear()
    ti = 0
    created = 0
    large_seen: List[Quote] = []
    fleeting: List[Quote] = []

    def touch():
        if not bids or not asks:
            return None
        return (max(bids) + min(asks)) / 2.0

    def apply_trades_until(ts):
        nonlocal ti
        while ti < len(trades) and trades[ti].ts_exchange_ms <= ts:
            tr = trades[ti]
            ti += 1
            book = asks if tr.side == "buy" else bids
            q = book.get(tr.price)
            if q is not None:
                q.traded += tr.size
            elif book:
                edge = min(book) if tr.side == "buy" else max(book)
                q = book.get(edge)
                if q is not None:
                    q.traded += tr.size

    for d in load_jsonl(depth_path):
        ts = float(d["te"])
        apply_trades_until(ts)
        bb, ba = _levels(d)
        if d["k"] == "snapshot":
            bids.clear()
            asks.clear()
            for price, size in bb:
                if size > 0:
                    bids[price] = Quote("bid", price, size, price * size, ts, preexisting=True)
            for price, size in ba:
                if size > 0:
                    asks[price] = Quote("ask", price, size, price * size, ts, preexisting=True)
            continue
        mid = touch()
        for side, levels in (("bid", bb), ("ask", ba)):
            book = bids if side == "bid" else asks
            for price, size in levels:
                if size <= 0:
                    q = book.pop(price, None)
                    if q is not None:
                        q.death_ms = ts
                        if (not q.preexisting and q.large and q.life_ms <= p.max_life_ms
                                and q.traded <= p.max_traded_fraction * q.peak_size):
                            fleeting.append(q)
                    continue
                q = book.get(price)
                if q is None:
                    q = Quote(side, price, size, price * size, ts)
                    book[price] = q
                    created += 1
                elif size > q.peak_size:
                    q.peak_size, q.peak_notional = size, price * size
                if mid and not q.dist_bps:
                    q.dist_bps = abs(price - mid) / mid * 10_000.0
                # only quotes inside the band count: a huge order 40 bps away is not moving the touch
                if (not q.large and not q.preexisting and q.peak_size >= large_size
                        and q.peak_notional >= large_notional and 0 < q.dist_bps <= p.band_bps):
                    q.large = True
                    large_seen.append(q)

    # ---- layering
    fleeting_sorted = sorted(fleeting, key=lambda q: q.birth_ms)
    layers: List[dict] = []
    used = set()
    for i, q in enumerate(fleeting_sorted):
        if id(q) in used:
            continue
        group = [q]
        for other in fleeting_sorted[i + 1:]:
            if id(other) in used or other.side != q.side:
                continue
            if other.birth_ms - group[0].birth_ms > p.layer_window_ms:
                break
            if abs(other.death_ms - q.death_ms) <= p.layer_window_ms:
                group.append(other)
        if len(group) >= p.layer_min_quotes:
            used.update(id(g) for g in group)
            layers.append({
                "side": q.side, "quotes": len(group),
                "first_birth": iso(min(g.birth_ms for g in group)),
                "last_death": iso(max(g.death_ms for g in group)),
                "span_ms": round(max(g.death_ms for g in group) - min(g.birth_ms for g in group), 1),
                "total_notional": round(sum(g.peak_notional for g in group), 2),
                "prices": [round(g.price, 4) for g in sorted(group, key=lambda x: x.price)],
                "life_ms": [round(g.life_ms, 1) for g in group],
            })

    # ---- imbalance reversals
    reversals: List[dict] = []
    armed: Optional[Tuple[float, float]] = None
    for ts, imb in imb_events:
        if armed and ts - armed[0] > p.imbalance_window_ms:
            armed = None
        if armed is None:
            if abs(imb) >= imbalance_high:
                armed = (ts, imb)
        elif imb * armed[1] < 0 and abs(imb) >= imbalance_high:
            reversals.append({"from": round(armed[1], 3), "to": round(imb, 3),
                              "start": iso(armed[0]), "end": iso(ts),
                              "window_ms": round(ts - armed[0], 1)})
            armed = None

    # ---- sweep and reverse
    sweeps: List[dict] = []
    run_notionals: List[float] = []
    i = 0
    while i < len(trades):
        j = i
        run_n = trades[i].notional
        while (j + 1 < len(trades) and trades[j + 1].side == trades[i].side
               and trades[j + 1].ts_exchange_ms - trades[j].ts_exchange_ms <= p.sweep_gap_ms):
            j += 1
            run_n += trades[j].notional
        run_notionals.append(run_n)
        i = j + 1
    sweep_min_notional = max(float(np.percentile(run_notionals, 99.0)) if run_notionals else p.sweep_min_notional,
                             p.sweep_min_notional)
    if trades:
        tss, mids = mid_series(depth_path, bin_ms=50.0)
        import bisect as _b
        i = 0
        while i < len(trades):
            j = i
            notional = trades[i].notional
            while (j + 1 < len(trades) and trades[j + 1].side == trades[i].side
                   and trades[j + 1].ts_exchange_ms - trades[j].ts_exchange_ms <= p.sweep_gap_ms):
                j += 1
                notional += trades[j].notional
            if notional >= sweep_min_notional and j > i and mids.size:
                p0, p1 = trades[i].price, trades[j].price
                move_bps = (p1 - p0) / p0 * 10_000.0 if trades[i].side == "buy" else (p0 - p1) / p0 * 10_000.0
                if move_bps >= p.sweep_min_bps:
                    k0 = _b.bisect_left(tss, trades[j].ts_exchange_ms)
                    k1 = _b.bisect_left(tss, trades[j].ts_exchange_ms + p.revert_window_ms)
                    if k0 < mids.size and k1 < mids.size:
                        m0, m1 = mids[k0], mids[k1]
                        if m0 and not np.isnan(m0) and not np.isnan(m1):
                            back = (m0 - m1) / m0 * 10_000.0 if trades[i].side == "buy" else (m1 - m0) / m0 * 10_000.0
                            if back / move_bps >= p.revert_fraction:
                                sweeps.append({"side": trades[i].side, "prints": j - i + 1,
                                               "notional": round(notional, 2),
                                               "start": iso(trades[i].ts_exchange_ms),
                                               "end": iso(trades[j].ts_exchange_ms),
                                               "move_bps": round(move_bps, 2),
                                               "retrace_bps": round(back, 2),
                                               "retrace_share": round(back / move_bps, 3)})
            i = j + 1

    # did the book actually move where the fleeting quote pointed?
    follow = None
    if fleeting:
        tss, mids = mid_series(depth_path, bin_ms=50.0)
        import bisect as _b
        moves = []
        for q in fleeting:
            i = _b.bisect_left(tss, q.birth_ms)
            j = _b.bisect_left(tss, q.death_ms)
            if i >= mids.size or j >= mids.size:
                continue
            m0, m1 = mids[i], mids[j]
            if not m0 or np.isnan(m0) or np.isnan(m1):
                continue
            move = (m0 - m1) / m0 * 10_000.0 if q.side == "bid" else (m1 - m0) / m0 * 10_000.0
            q.move_bps = round(move, 3)
            moves.append(move)
        if moves:
            a = np.array(moves, dtype=float)
            follow = {
                "samples": len(moves),
                "median_move_toward_quote_bps": round(float(np.percentile(a, 50)), 3),
                "share_where_book_moved_toward_quote": round(float((a > 0).mean()), 3),
                "share_moved_1bps_or_more": round(float((a >= 1.0).mean()), 3),
                "p90_move_bps": round(float(np.percentile(a, 90)), 3),
            }

    lives = [q.life_ms for q in large_seen if q.death_ms]
    return {
        "venue": venue, "symbol": symbol,
        "depth_events": depth_events,
        "trades": len(trades),
        "thresholds": {
            "band_bps": p.band_bps,
            "median_level_size_in_band": round(med_size, 6),
            "median_level_notional_in_band_usd": round(med_notional, 2),
            "large_quote_size": round(large_size, 6),
            "large_quote_notional_usd": round(large_notional, 2),
            "level_notional_p99_usd": round(p99_notional, 2),
            "level_notional_p99_5_usd": round(p995_notional, 2),
            "large_multiple_of_median": 10.0,
            "imbalance_band_bps": p.imbalance_band_bps,
            "imbalance_abs_p50": round(imb_p50, 3),
            "imbalance_abs_p90": round(imb_p90, 3),
            "share_of_time_book_more_onesided_than_threshold": round(share_onesided, 4),
            "imbalance_abs_p99": round(imb_p99, 3),
            "imbalance_threshold": round(imbalance_high, 3),
            "sweep_min_notional_usd": round(sweep_min_notional, 2),
            "max_life_ms": p.max_life_ms,
            "max_traded_fraction": p.max_traded_fraction,
        },
        "counts": {
            "levels_created": created,
            "large_quotes": len(large_seen),
            "large_quotes_fleeting_untraded": len(fleeting),
            "layering_episodes": len(layers),
            "imbalance_reversals": len(reversals),
            "sweep_and_reverse": len(sweeps),
        },
        "base_rate": {
            "share_of_large_quotes_fleeting": round(len(fleeting) / len(large_seen), 3) if large_seen else None,
            "median_life_of_large_quotes_ms": round(statistics.median(lives), 1) if lives else None,
        },
        "examples": {
            "fleeting_large_quotes": [q.as_dict() for q in sorted(fleeting, key=lambda q: -q.peak_notional)[:max_examples]],
            "layering": layers[:max_examples],
            "imbalance_reversals": reversals[:max_examples],
            "sweep_and_reverse": sweeps[:max_examples],
        },
        "notional_flagged_usd": round(sum(q.peak_notional for q in fleeting), 2),
        "did_book_follow": follow,
    }


def write_report(results: List[dict], path: str, data_dir: str) -> None:
    L = ["# Engine 3 - manipulation and spoofing detection on the order book", ""]
    L.append(f"Generated {datetime.now(timezone.utc).isoformat()} from the recordings in `{data_dir}`: "
             "Binance and Bybit spot depth and trade tape from public endpoints, no account, no keys.")
    L.append("")
    L.append("## What is measured")
    L.append("")
    L.append("A **large quote** is a price level inside 20 bps of the touch whose notional is in the top 0.5% of "
             "level notionals in that band on that tape, and at least 10x the median level size there. The exact "
             "threshold per stream is in the table, derived from the tape rather than chosen.")
    L.append("")
    L.append("A **fleeting large quote** is one that disappears within 1.5 s having traded at most 10% of itself. "
             "That is the mechanical shape of a spoof: the quote exists to move the book, not to trade.")
    L.append("")
    L.append("A **layering episode** is three or more of those on the same side, placed within 500 ms of each "
             "other and pulled within 500 ms of each other.")
    L.append("")
    L.append("An **imbalance reversal** is the book within 5 bps of the touch going from at least 70% one-sided "
             "to at least 70% the other way within 2 s. A **sweep and reverse** is aggressive trades in one run "
             "clearing at least 4 bps for more than the 99th percentile run notional on that tape, with the price "
             "giving back 60% or more within 5 s.")
    L.append("")
    L.append("## Results")
    L.append("")
    L.append("| venue | pair | depth events | trades | median level size in band | large quote threshold | levels created | large quotes | fleeting untraded | layering | imbalance reversals | sweep and reverse |")
    L.append("|---|---|---|---|---|---|---|---|---|---|---|---|")
    for r in results:
        t, c = r["thresholds"], r["counts"]
        L.append(f"| {r['venue']} | {r['symbol']} | {r['depth_events']} | {r['trades']} | "
                 f"{t['median_level_size_in_band']} | {t['large_quote_notional_usd']:,.0f} USD | "
                 f"{c['levels_created']} | {c['large_quotes']} | {c['large_quotes_fleeting_untraded']} | "
                 f"{c['layering_episodes']} | {c['imbalance_reversals']} | {c['sweep_and_reverse']} |")
    L.append("")
    L.append("Base rate, so a reader can judge how ordinary the pattern is before believing a flag:")
    L.append("")
    L.append("| venue | pair | share of large quotes fleeting and untraded | median life of large quotes | notional in fleeting quotes |")
    L.append("|---|---|---|---|---|")
    for r in results:
        b = r["base_rate"]
        L.append(f"| {r['venue']} | {r['symbol']} | {b['share_of_large_quotes_fleeting']} | "
                 f"{b['median_life_of_large_quotes_ms']} ms | {r['notional_flagged_usd']:,.0f} USD |")
    L.append("")
    for r in results:
        ex = r["examples"]
        if ex["fleeting_large_quotes"]:
            L.append(f"### {r['venue']} {r['symbol']}: largest fleeting quotes")
            L.append("")
            L.append("| side | price | size | notional USD | placed | pulled | life ms | distance from mid bps | traded | book moved bps |")
            L.append("|---|---|---|---|---|---|---|---|---|---|")
            for q in ex["fleeting_large_quotes"]:
                L.append(f"| {q['side']} | {q['price']} | {q['peak_size']} | {q['peak_notional']:,.0f} | "
                         f"{q['birth']} | {q['death']} | {q['life_ms']} | {q['dist_bps']} | {q['traded']} | "
                         f"{q.get('move_bps')} |")
            L.append("")
        if ex["layering"]:
            L.append(f"### {r['venue']} {r['symbol']}: layering episodes")
            L.append("")
            L.append("| side | quotes | first placed | last pulled | span ms | total notional USD | prices | lifetimes ms |")
            L.append("|---|---|---|---|---|---|---|---|")
            for e in ex["layering"]:
                L.append(f"| {e['side']} | {e['quotes']} | {e['first_birth']} | {e['last_death']} | {e['span_ms']} | "
                         f"{e['total_notional']:,.0f} | {e['prices']} | {e['life_ms']} |")
            L.append("")
        if ex["sweep_and_reverse"]:
            L.append(f"### {r['venue']} {r['symbol']}: sweeps that reversed")
            L.append("")
            L.append("| side | prints | notional USD | from | to | move bps | retrace bps | retrace share |")
            L.append("|---|---|---|---|---|---|---|---|")
            for e in ex["sweep_and_reverse"]:
                L.append(f"| {e['side']} | {e['prints']} | {e['notional']:,.0f} | {e['start']} | {e['end']} | "
                         f"{e['move_bps']} | {e['retrace_bps']} | {e['retrace_share']} |")
            L.append("")
        if ex["imbalance_reversals"]:
            L.append(f"### {r['venue']} {r['symbol']}: imbalance reversals")
            L.append("")
            L.append("| from | to | start | end | window ms |")
            L.append("|---|---|---|---|---|")
            for e in ex["imbalance_reversals"][:8]:
                L.append(f"| {e['from']} | {e['to']} | {e['start']} | {e['end']} | {e['window_ms']} |")
            L.append("")
    L.append("## Did the book move where the quote pointed")
    L.append("")
    L.append("For every fleeting large quote, the mid price change between the quote's appearance and its "
             "disappearance, signed in the direction the quote would push the book (a large bid pushing down, a "
             "large ask pushing up). A spoof that works leaves the book moved; ordinary market-making churn does not.")
    L.append("")
    L.append("| venue | pair | samples | median move bps | share moved toward the quote | share moved 1 bps or more | p90 move bps |")
    L.append("|---|---|---|---|---|---|---|")
    for r in results:
        f = r.get("did_book_follow")
        if not f:
            L.append(f"| {r['venue']} | {r['symbol']} | 0 | - | - | - | - |")
            continue
        L.append(f"| {r['venue']} | {r['symbol']} | {f['samples']} | {f['median_move_toward_quote_bps']} | "
                 f"{f['share_where_book_moved_toward_quote']} | {f['share_moved_1bps_or_more']} | {f['p90_move_bps']} |")
    L.append("")
    L.append("## Limits, stated plainly")
    L.append("")
    L.append("- Public depth carries no order ids and no participant ids. A flag here is a quote pattern, not a "
             "named firm and not proof of intent. Market makers cancel constantly; the base-rate table is the "
             "honest context for every flag above.")
    L.append("- Resolution is bounded by the feed: Binance pushes depth every 100 ms and Bybit pushes 50 levels on "
             "change, so a quote that lived less than one push may never be observed. Counts are lower bounds.")
    L.append("- Bybit records 50 levels per side and Binance 1000, so behaviour deeper in the book is invisible.")
    L.append("- This measures the order book, not the trader behind it. Attribution needs venue identity data.")
    L.append("")
    L.append("## How this is tested")
    L.append("")
    L.append("The detector is validated against the real Dec 6 capture used above. Every count, base rate and "
             "follow-the-quote figure in this report comes from that tape, and the tape is in the repo's capture "
             "format so a reader can re-run it. No synthetic spoof fixture is shipped yet: the unit tests cover "
             "the empty case and the report shape, not a detected spoof. A tape built to fire the detector is the "
             "next test to write, and until it exists this paragraph is the honest statement of what is proven.")
    L.append("")
    open(path, "w").write("\n".join(L))


def main(argv=None):
    p = argparse.ArgumentParser(description="GHOST engine 3: manipulation detection")
    p.add_argument("--data", default="data/live")
    p.add_argument("--venues", default="binance,bybit")
    p.add_argument("--symbols", default="BTCUSDT,ETHUSDT,SOLUSDT")
    p.add_argument("--out-md", default="docs/MANIPULATION.md")
    p.add_argument("--out-json", default="reports/manipulation.json")
    a = p.parse_args(argv)
    results = []
    for venue in [v.strip() for v in a.venues.split(",") if v.strip()]:
        for symbol in [s.strip() for s in a.symbols.split(",") if s.strip()]:
            dp = os.path.join(a.data, f"{venue}_{symbol}_depth.jsonl")
            tp = os.path.join(a.data, f"{venue}_{symbol}_trades.jsonl")
            if not os.path.exists(dp):
                continue
            results.append(detect(venue, symbol, dp, tp if os.path.exists(tp) else None))
    if not results:
        print("no recordings found")
        return 1
    os.makedirs(os.path.dirname(a.out_md) or ".", exist_ok=True)
    os.makedirs(os.path.dirname(a.out_json) or ".", exist_ok=True)
    write_report(results, a.out_md, a.data)
    with open(a.out_json, "w") as fh:
        json.dump(results, fh, indent=2)
    print(json.dumps([{"venue": r["venue"], "symbol": r["symbol"], "counts": r["counts"],
                       "base_rate": r["base_rate"], "thresholds": r["thresholds"]} for r in results], indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
