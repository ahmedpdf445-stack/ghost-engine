"""Step 2 of GHOST: does another cluster of executions reproduce a parent order?

Method, all of it measurable from the public tape:

1. Anchor: every child order of a reconstructed parent, with its time, size
   and price.
2. Candidate echo: a different child order, same side and pair, starting
   0 < dt <= max_lag_ms after an anchor, sized within `size_ratio` of it and
   priced within `price_tolerance_bps` of it.
3. Lag spectrum: the distribution of dt over all anchor/echo pairs, in 1 ms
   bins. A copier puts a spike at its own delay; unrelated flow spreads out.
4. Match rate: the share of anchors that have an echo within `lag_tol_ms` of
   the peak of that spectrum.
5. Significance: the same whole procedure (spectrum, peak, match rate) is run
   on shuffled anchor sets drawn from the same tape and side. The p-value is
   the share of shuffles whose *best lag anywhere* reaches the observed peak
   count, so searching 1000 lag bins cannot manufacture significance.
6. Lag consistency: the share of matched anchors whose delay sits within
   2 ms of the median delay. A copier repeats at a stable delay.

What this can and cannot say: the public tape has no participant ids, so a
result means "this cluster of executions reproduces that parent's fills at a
stable delay". It does not name the firm, and the confidence is a statistical
score, not an identification.
"""
from __future__ import annotations

import random
import statistics
from dataclasses import dataclass
from typing import List, Optional, Sequence, Tuple

import numpy as np

from .reconstruct import Burst, ParentOrder


@dataclass
class FollowerParams:
    max_lag_ms: float = 1000.0
    size_ratio: float = 3.0
    price_tolerance_bps: float = 10.0
    permutations: int = 200
    lag_tol_ms: float = 10.0        # matching band around the peak lag
    lag_consistency_ms: float = 2.0
    bin_ms: float = 1.0


@dataclass
class FollowerResult:
    parent: ParentOrder
    anchors: int
    matched: int
    match_rate: float
    lag_peak_ms: Optional[float]
    lag_median_ms: Optional[float]
    lag_p25_ms: Optional[float]
    lag_p75_ms: Optional[float]
    consistency: Optional[float]
    follower_bursts: int
    follower_size: float
    follower_notional: float
    take_ratio: float
    baseline_match_rate: float
    p_value: Optional[float]
    confidence: float
    xcorr_peak_lag_ms: Optional[float]
    xcorr_peak: Optional[float]
    verdict: str
    deltas: List[float] = None
    candidates_considered: int = 0
    notes: str = ""


def _candidates(anchor: Burst, others: Sequence[Burst], p: FollowerParams) -> List[Burst]:
    out = []
    if anchor.size <= 0:
        return out
    lo, hi = anchor.size / p.size_ratio, anchor.size * p.size_ratio
    for b in others:
        dt = b.start_ms - anchor.start_ms
        if dt <= 0 or dt > p.max_lag_ms:
            continue
        if b.side != anchor.side or not (lo <= b.size <= hi):
            continue
        if anchor.vwap and abs(b.vwap - anchor.vwap) / anchor.vwap * 10_000.0 > p.price_tolerance_bps:
            continue
        out.append(b)
    return out


def _arrays(pool: Sequence[Burst]):
    return (
        np.array([b.start_ms for b in pool], dtype=float),
        np.array([b.size for b in pool], dtype=float),
        np.array([b.vwap for b in pool], dtype=float),
    )


def _lag_histogram(anchors: Sequence[Burst], pool: Sequence[Burst], p: FollowerParams,
                   times=None, sizes=None, vwaps=None) -> np.ndarray:
    nb = int(p.max_lag_ms / p.bin_ms) + 1
    hist = np.zeros(nb)
    if times is None:
        times, sizes, vwaps = _arrays(pool)
    if len(times) == 0:
        return hist
    for a in anchors:
        if a.size <= 0:
            continue
        m = (sizes >= a.size / p.size_ratio) & (sizes <= a.size * p.size_ratio)
        if a.vwap:
            m &= np.abs(vwaps - a.vwap) / a.vwap * 10_000.0 <= p.price_tolerance_bps
        d = times[m] - a.start_ms
        d = d[(d > 0) & (d <= p.max_lag_ms)]
        if d.size:
            np.add.at(hist, np.minimum((d / p.bin_ms).astype(int), nb - 1), 1)
    return hist


def _matched_in_band(anchors: Sequence[Burst], pool: Sequence[Burst], p: FollowerParams,
                     lag: float, tol: float) -> Tuple[int, List[float], List[Burst]]:
    matched, deltas, used = 0, [], []
    for a in anchors:
        hits = [b for b in _candidates(a, pool, p) if abs((b.start_ms - a.start_ms) - lag) <= tol]
        if hits:
            matched += 1
            deltas.append(min(hits, key=lambda b: abs((b.start_ms - a.start_ms) - lag)).start_ms - a.start_ms)
            used.extend(hits)
    return matched, deltas, used


def _xcorr_peak(anchors: Sequence[Burst], pool: Sequence[Burst], p: FollowerParams,
                bin_ms: float = 1.0) -> Tuple[Optional[float], Optional[float]]:
    if not anchors or not pool:
        return None, None
    lo = min(a.start_ms for a in anchors)
    hi = max(a.start_ms for a in anchors) + p.max_lag_ms
    n = int((hi - lo) / bin_ms) + 2
    if n < 10:
        return None, None
    x, y = np.zeros(n), np.zeros(n)
    for a in anchors:
        i = int((a.start_ms - lo) / bin_ms)
        if 0 <= i < n:
            x[i] += a.size
    for b in pool:
        i = int((b.start_ms - lo) / bin_ms)
        if 0 <= i < n:
            y[i] += b.size
    x, y = x - x.mean(), y - y.mean()
    if not x.any() or not y.any():
        return None, None
    lags = int(p.max_lag_ms / bin_ms)
    corr = np.correlate(y, x, mode="full")[n - 1: n - 1 + lags + 1]
    norm = np.sqrt((x * x).sum() * (y * y).sum())
    if norm <= 0:
        return None, None
    corr = corr / norm
    k = int(np.argmax(corr))
    return k * bin_ms, float(corr[k])


def analyse_parent(parent: ParentOrder, all_bursts: Sequence[Burst],
                   p: Optional[FollowerParams] = None, seed: int = 7) -> FollowerResult:
    p = p or FollowerParams()
    parent_ids = {id(c) for c in parent.children}
    lo, hi = parent.start_ms - p.max_lag_ms, parent.end_ms + p.max_lag_ms
    pool = [b for b in all_bursts
            if id(b) not in parent_ids and b.venue == parent.venue and b.symbol == parent.symbol
            and b.side == parent.side and lo <= b.start_ms <= hi]
    anchors = list(parent.children)

    times, sizes, vwaps = _arrays(pool)
    hist = _lag_histogram(anchors, pool, p, times, sizes, vwaps)
    if hist.size == 0 or hist.max() == 0:
        return FollowerResult(
            parent=parent, anchors=len(anchors), matched=0, match_rate=0.0, lag_peak_ms=None,
            lag_median_ms=None, lag_p25_ms=None, lag_p75_ms=None, consistency=None,
            follower_bursts=0, follower_size=0.0, follower_notional=0.0, take_ratio=0.0,
            baseline_match_rate=0.0, p_value=None, confidence=0.0,
            xcorr_peak_lag_ms=None, xcorr_peak=None, verdict="no echo found",
            deltas=[], candidates_considered=0,
            notes="no same-side child order followed any anchor inside the lag window")

    peak_idx = int(np.argmax(hist))
    peak_lag = peak_idx * p.bin_ms
    peak_count = float(hist[peak_idx])

    cand_ids = set()
    for a in anchors:
        for b in _candidates(a, pool, p):
            cand_ids.add(id(b))
    matched, deltas, used = _matched_in_band(anchors, pool, p, peak_lag, p.lag_tol_ms)
    match_rate = matched / len(anchors) if anchors else 0.0

    # null: same procedure on shuffled anchors drawn from the same tape and side
    rng = random.Random(seed)
    null_peak_counts, null_band_rates = [], []
    if len(times):
        anchor_sizes = [a.size for a in anchors]
        for _ in range(p.permutations):
            fake = [Burst(venue=parent.venue, symbol=parent.symbol, side=parent.side,
                          start_ms=float(rng.choice(times)), end_ms=0.0, n_prints=1,
                          size=float(rng.choice(anchor_sizes)), notional=0.0,
                          vwap=float(parent.vwap), price_min=0.0, price_max=0.0)
                    for _ in range(len(anchors))]
            h = _lag_histogram(fake, pool, p, times, sizes, vwaps)
            null_peak_counts.append(float(h.max()))
            m, _, _ = _matched_in_band(fake, pool, p, peak_lag, p.lag_tol_ms)
            null_band_rates.append(m / len(fake) if fake else 0.0)
        baseline = statistics.fmean(null_band_rates)
        p_value = sum(1 for c in null_peak_counts if c >= peak_count) / len(null_peak_counts)
    else:
        baseline, p_value = 0.0, None

    lag_med = statistics.median(deltas) if deltas else None
    lag_p25 = float(np.percentile(deltas, 25)) if deltas else None
    lag_p75 = float(np.percentile(deltas, 75)) if deltas else None
    consistency = None
    if deltas and lag_med is not None:
        consistency = sum(1 for d in deltas if abs(d - lag_med) <= p.lag_consistency_ms) / len(deltas)

    xlag, xcorr = _xcorr_peak(anchors, pool, p)

    uniq = {(round(b.start_ms, 3), round(b.size, 9)): b for b in used}
    follower_size = sum(b.size for b in uniq.values())
    follower_notional = sum(b.notional or b.size * parent.vwap for b in uniq.values())
    take_ratio = follower_notional / parent.notional if parent.notional else 0.0

    if p_value is None:
        confidence = 0.0
    else:
        confidence = round((1.0 - p_value) * (0.5 + 0.5 * (consistency or 0.0)), 3)

    if match_rate == 0:
        verdict = "no echo found"
    elif p_value is not None and p_value <= 0.05 and (consistency or 0) >= 0.5:
        verdict = "reproducing cluster found"
    elif p_value is not None and p_value <= 0.05:
        verdict = "echo above baseline, lag unstable"
    else:
        verdict = "echo not distinguishable from same-side flow"

    return FollowerResult(
        parent=parent, anchors=len(anchors), matched=matched, match_rate=match_rate,
        lag_peak_ms=peak_lag, lag_median_ms=lag_med, lag_p25_ms=lag_p25, lag_p75_ms=lag_p75,
        consistency=consistency, follower_bursts=len(uniq), follower_size=follower_size,
        follower_notional=follower_notional, take_ratio=take_ratio,
        baseline_match_rate=baseline, p_value=p_value, confidence=confidence,
        xcorr_peak_lag_ms=xlag, xcorr_peak=xcorr, verdict=verdict,
        deltas=list(deltas), candidates_considered=len(cand_ids),
        notes=("Public tape has no participant ids: this is a cluster of executions that "
               "reproduces the parent's fills at a stable delay, not a named firm."),
    )


def describe(result: FollowerResult) -> dict:
    r = result
    return {
        "symbol": r.parent.symbol, "venue": r.parent.venue, "side": r.parent.side,
        "parent_children": r.anchors, "parent_notional_usd": round(r.parent.notional, 2),
        "parent_window_ms": round(r.parent.duration_ms, 1),
        "matched_children": r.matched, "match_rate": round(r.match_rate, 3),
        "lag_peak_ms": r.lag_peak_ms,
        "lag_median_ms": None if r.lag_median_ms is None else round(r.lag_median_ms, 1),
        "lag_p25_p75_ms": [None if r.lag_p25_ms is None else round(r.lag_p25_ms, 1),
                           None if r.lag_p75_ms is None else round(r.lag_p75_ms, 1)],
        "lag_consistency": None if r.consistency is None else round(r.consistency, 3),
        "baseline_match_rate": round(r.baseline_match_rate, 3), "p_value": r.p_value,
        "confidence": r.confidence, "xcorr_peak_lag_ms": r.xcorr_peak_lag_ms,
        "xcorr_peak": None if r.xcorr_peak is None else round(r.xcorr_peak, 3),
        "follower_bursts": r.follower_bursts,
        "follower_notional_usd": round(r.follower_notional, 2),
        "take_ratio": round(r.take_ratio, 3), "verdict": r.verdict, "notes": r.notes,
    }
