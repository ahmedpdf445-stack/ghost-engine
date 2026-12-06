"""Detection sensitivity: what could this test have found on this tape?

This injects a synthetic copier into the *real* recording - bursts placed at a
fixed lag after a share of a real parent's children - and reruns the follower
test. It answers one question: at this parent's size and this tape's density,
which copiers would have been caught?

Injected bursts are the only synthetic element anywhere in GHOST, they exist
only inside this measurement, and nothing here is reported as a market finding.
"""
from __future__ import annotations

import random
from typing import Sequence

from .follower import FollowerParams, analyse_parent
from .reconstruct import Burst, ParentOrder


def power_check(parent: ParentOrder, all_bursts: Sequence[Burst],
                p: FollowerParams = None, lag_ms: float = 8.0,
                echo_fractions=(1.0, 0.7, 0.5, 0.3), trials: int = 3, seed: int = 11) -> dict:
    p = p or FollowerParams(permutations=100)
    rows = []
    for frac in echo_fractions:
        detected = 0
        lags = []
        for t in range(trials):
            rng = random.Random(seed + t)
            injected = []
            for c in parent.children:
                if rng.random() <= frac:
                    injected.append(Burst(
                        venue=parent.venue, symbol=parent.symbol, side=parent.side,
                        start_ms=c.start_ms + lag_ms, end_ms=c.start_ms + lag_ms, n_prints=1,
                        size=c.size * 0.8, notional=c.notional * 0.8, vwap=c.vwap,
                        price_min=c.vwap, price_max=c.vwap,
                    ))
            res = analyse_parent(parent, list(all_bursts) + injected, p, seed=seed + t)
            if res.verdict == "reproducing cluster found":
                detected += 1
                lags.append(res.lag_median_ms)
        rows.append({
            "echo_fraction": frac,
            "injected_per_trial": round(len(parent.children) * frac),
            "detected": detected,
            "trials": trials,
            "median_lag_found_ms": sorted(lags)[len(lags) // 2] if lags else None,
        })
    floor = None
    for r in rows:
        if r["detected"] == r["trials"]:
            floor = r["echo_fraction"]
        else:
            break
    return {
        "parent": {"venue": parent.venue, "symbol": parent.symbol, "side": parent.side,
                   "children": parent.n_children, "notional_usd": round(parent.notional, 2)},
        "injected_lag_ms": lag_ms,
        "rows": rows,
        "detects_at_or_above": floor,
        "note": ("Injected bursts are synthetic and exist only in this sensitivity measurement. "
                 "A fraction that is detected in every trial is the smallest copier this test "
                 "would reliably catch on this tape at this parent size."),
    }
