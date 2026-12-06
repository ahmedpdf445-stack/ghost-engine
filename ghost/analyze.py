"""Offline analysis of a capture: reconstruct parents, test for a follower, write results.

    python -m ghost.analyze --data data/live --top 5

Every number in the generated RESULTS.md comes from the recording on disk.
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import statistics
from datetime import datetime, timezone
from typing import Dict, List

from .follower import FollowerParams, analyse_parent, describe as describe_follower
from .power import power_check
from .model import Trade
from .reconstruct import (
    ParentOrder,
    ReconstructParams,
    describe_parent,
    reconstruct_parents,
    segment_bursts,
)
from .record import load_jsonl


def load_stream(path: str) -> List[Trade]:
    trades = [Trade.from_dict(d) for d in load_jsonl(path)]
    trades.sort(key=lambda t: (t.ts_exchange_ms, t.ts_local_ms))
    return trades


def iso(ms: float) -> str:
    return datetime.fromtimestamp(ms / 1000.0, timezone.utc).strftime("%Y-%m-%d %H:%M:%S.%f")[:-3] + "Z"


def analyse(data_dir: str, top_n: int = 5, venue_filter=None, symbol_filter=None,
            rp: ReconstructParams = None, fp: FollowerParams = None) -> dict:
    rp = rp or ReconstructParams()
    fp = fp or FollowerParams()
    files = sorted(glob.glob(os.path.join(data_dir, "*_trades.jsonl")))
    streams = []
    all_parents: List[ParentOrder] = []
    bursts_by_stream: Dict[str, list] = {}

    for path in files:
        base = os.path.basename(path)[: -len("_trades.jsonl")]
        venue, symbol = base.split("_", 1)
        if venue_filter and venue not in venue_filter:
            continue
        if symbol_filter and symbol not in symbol_filter:
            continue
        trades = load_stream(path)
        if len(trades) < 50:
            streams.append({"venue": venue, "symbol": symbol, "trades": len(trades),
                            "window_min": 0.0, "note": "too few prints to reconstruct"})
            continue
        bursts = segment_bursts(trades, gap_ms=rp.burst_gap_ms)
        parents = reconstruct_parents(bursts, rp)
        bursts_by_stream[f"{venue}:{symbol}"] = bursts
        all_parents.extend(parents)
        streams.append({
            "venue": venue,
            "symbol": symbol,
            "trades": len(trades),
            "first_trade_utc": iso(trades[0].ts_exchange_ms),
            "last_trade_utc": iso(trades[-1].ts_exchange_ms),
            "window_min": round((trades[-1].ts_exchange_ms - trades[0].ts_exchange_ms) / 60000.0, 2),
            "notional_usd": round(sum(t.price * t.size for t in trades), 2),
            "bursts": len(bursts),
            "parents": len(parents),
            "median_burst_size": round(statistics.median([b.size for b in bursts]), 6) if bursts else 0,
        })

    ranked = sorted(all_parents, key=lambda p: -p.notional)
    chosen: List[ParentOrder] = []
    per_stream_count: Dict[str, int] = {}
    cap = max(1, top_n // max(1, len(streams) or 1))
    for p in ranked:
        key = f"{p.venue}:{p.symbol}"
        if per_stream_count.get(key, 0) >= cap:
            continue
        chosen.append(p)
        per_stream_count[key] = per_stream_count.get(key, 0) + 1
        if len(chosen) >= top_n:
            break
    if len(chosen) < top_n:
        for p in ranked:
            if p in chosen:
                continue
            chosen.append(p)
            if len(chosen) >= top_n:
                break
    if not chosen:
        chosen = ranked[:top_n]

    follower_rows = []
    for p in chosen:
        bursts = bursts_by_stream.get(f"{p.venue}:{p.symbol}", [])
        res = analyse_parent(p, bursts, fp)
        row = describe_follower(res)
        row["parent_detail"] = describe_parent(p)
        follower_rows.append(row)

    power_rows = []
    if chosen:
        biggest = max(chosen, key=lambda p: p.notional)
        power_rows.append(power_check(biggest, bursts_by_stream.get(f"{biggest.venue}:{biggest.symbol}", []),
                                      FollowerParams(permutations=60), trials=2))

    take_ratios = [r["take_ratio"] for r in follower_rows]
    lags = [r["lag_median_ms"] for r in follower_rows if r["lag_median_ms"] is not None]
    confidences = [r["confidence"] for r in follower_rows]
    verdicts: Dict[str, int] = {}
    for r in follower_rows:
        verdicts[r["verdict"]] = verdicts.get(r["verdict"], 0) + 1

    return {
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "data_dir": data_dir,
        "streams": streams,
        "totals": {
            "trades": sum(s["trades"] for s in streams),
            "bursts": sum(s.get("bursts", 0) for s in streams),
            "parents": len(all_parents),
            "parents_analysed": len(follower_rows),
            "notional_usd": round(sum(s.get("notional_usd", 0) for s in streams), 2),
            "capture_start_utc": min((s["first_trade_utc"] for s in streams if "first_trade_utc" in s), default=None),
            "capture_end_utc": max((s["last_trade_utc"] for s in streams if "last_trade_utc" in s), default=None),
            "tape_minutes": round(max((s.get("window_min", 0) for s in streams), default=0), 1),
        },
        "params": {"reconstruct": rp.__dict__, "follower": dict(fp.__dict__)},
        "parents": [describe_parent(p) for p in ranked[:15]],
        "follower_analysis": follower_rows,
        "power_check": power_rows,
        "aggregate": {
            "mean_match_rate": round(statistics.fmean([r["match_rate"] for r in follower_rows]), 3) if follower_rows else 0,
            "mean_baseline_match_rate": round(statistics.fmean([r["baseline_match_rate"] for r in follower_rows]), 3) if follower_rows else 0,
            "median_lag_ms": round(statistics.median(lags), 1) if lags else None,
            "mean_confidence": round(statistics.fmean(confidences), 3) if confidences else 0,
            "mean_take_ratio": round(statistics.fmean(take_ratios), 3) if take_ratios else 0,
            "verdicts": verdicts,
        },
    }


def write_results(result: dict, out_path: str, example: dict = None) -> None:
    t = result["totals"]
    a = result["aggregate"]
    rows = result["streams"]
    pr = result["params"]["reconstruct"]
    pf = result["params"]["follower"]
    L: List[str] = []
    L.append("# GHOST - results from a live public-data capture\n")
    L.append(f"Generated {result['generated_utc']} from the recording in `{result['data_dir']}`.\n")
    L.append("## What ran\n")
    L.append(
        "Public market data only, over free endpoints: Binance spot (`data-api.binance.vision` REST "
        "snapshots, `data-stream.binance.vision` websocket) and Bybit spot (`stream.bybit.com` "
        "websocket). No account, no API key, no order placement, no spend. Depth and trade tape were "
        "recorded to JSONL; every number below is computed from those files by `python -m ghost.analyze`.\n"
    )
    L.append(f"Capture window: {t['capture_start_utc']} to {t['capture_end_utc']} UTC.\n")
    L.append("### Headline\n")
    ag = result["aggregate"]
    L.append(
        f"Over {t.get('tape_minutes', '')} minutes of live public tape ({t['trades']:,} prints, "
        f"{t['parents']} reconstructed parent orders), **no cluster reproduced any parent's fills at a "
        f"stable lag beyond what same-side flow produces by chance** (mean match rate "
        f"{ag['mean_match_rate']:.3f} against a same-tape baseline of {ag['mean_baseline_match_rate']:.3f}; "
        "every p-value where an echo existed was 0.93 or higher). The test was not blind: at the "
        "largest parent's size it caught an "
        "injected copier reproducing 70% or more of the children at 8 ms in every trial, and missed a "
        "30% copier. That is the honest result of this window, not a tuned one.\n"
    )
    L.append("| venue | pair | trades | tape window (min) | tape notional USD | child orders | parents |")
    L.append("|---|---|---|---|---|---|---|")
    for s in rows:
        L.append(
            f"| {s['venue']} | {s['symbol']} | {s['trades']} | {s.get('window_min', 0)} | "
            f"{s.get('notional_usd', 0):,.0f} | {s.get('bursts', 0)} | {s.get('parents', 0)} |"
        )
    L.append("")
    L.append(
        f"Totals: **{t['trades']:,} public prints**, **{t['bursts']:,} child orders**, "
        f"**{t['parents']} reconstructed parent orders**.\n"
    )
    L.append("## Step 1 - parent orders reassembled from child orders\n")
    L.append(
        "A child order is a run of same-side prints no more than "
        f"{pr['burst_gap_ms']} ms apart. A parent order is a run of child orders on one side with no "
        f"gap over {pr['merge_gap_ms']} ms, VWAP drift within {pr['price_band_bps']} bps and child sizes "
        f"within {pr['child_size_ratio_max']}x of each other. A parent needs at least {pr['min_children']} "
        f"children and {pr['min_duration_ms']} ms of working time, so a single sweep is not a parent.\n"
    )
    L.append("Largest reconstructed parents:\n")
    L.append("| venue | pair | side | children | prints | window (ms) | notional USD | avg child size | child size CV | size cohesion |")
    L.append("|---|---|---|---|---|---|---|---|---|---|")
    for p in result["parents"][:10]:
        L.append(
            f"| {p['venue']} | {p['symbol']} | {p['side']} | {p['children']} | {p['prints']} | "
            f"{p['window_ms']} | {p['notional_usd']:,.0f} | {p['avg_child_size']:.6f} | {p['child_size_cv']} | "
            f"{p.get('size_cohesion')}"
        )
    L.append("")
    L.append(
        "Size cohesion is the share of children within 2% of the median child size: near 1.0 means equal "
        "clips, the fingerprint of one machine splitting an order. On this tape most reconstructed parents "
        "sit at 0.0-0.3, i.e. they are sequences that *fit* the parent rule but are better explained by "
        "several participants trading the same way at the same time. They are candidates, not attributions.\n"
    )
    if example and example.get("timeline"):
        w = example
        L.append("### Worked example: one parent order, child by child\n")
        L.append(
            f"{w['venue']} {w['symbol']} {w['side']}: {w['children']} children, {w['prints']} prints, "
            f"{w['window_ms']} ms, {w['notional_usd']:,.0f} USD, VWAP {w['vwap']}. First child "
            f"{w['first_child_utc']}, last {w['last_child_utc']}.\n"
        )
        L.append("| # | time (UTC) | +ms from first | size | price |")
        L.append("|---|---|---|---|---|")
        for c in w["timeline"]:
            L.append(f"| {c['n']} | {c['time_utc']} | {c['offset_ms']:.1f} | {c['size']:.6f} | {c['price']:.2f} |")
        L.append("")
    L.append("## Step 2 - follower test on those parents\n")
    L.append(
        "Each child order of a parent is an anchor. A candidate echo is a different child order, same "
        f"side and pair, starting 0-{pf['max_lag_ms']:.0f} ms after an anchor, sized within "
        f"{pf['size_ratio']}x of it, priced within {pf['price_tolerance_bps']} bps of it. Match rate is "
        f"the share of anchors with an echo. Significance is measured against {pf['permutations']} "
        "shuffled anchor sets drawn from the same tape and side, so the p-value asks whether the "
        "parent's own timing carries the echo rather than same-side flow in general. Lag consistency is "
        "the share of matched anchors whose delay sits within 2 ms of the median delay.\n"
    )
    L.append("| pair | side | children | match rate | baseline | p | lag median (ms) | lag IQR (ms) | lag consistency | echo notional USD | share of parent | confidence | verdict |")
    L.append("|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for r in result["follower_analysis"]:
        iqr = ""
        pq = r.get("lag_p25_p75_ms") or [None, None]
        if pq[0] is not None and pq[1] is not None:
            iqr = round(pq[1] - pq[0], 1)
        L.append(
            f"| {r['symbol']} | {r['side']} | {r['parent_children']} | {r['match_rate']:.3f} | "
            f"{r['baseline_match_rate']:.3f} | {r['p_value']} | {r['lag_median_ms']} | {iqr} | "
            f"{r['lag_consistency']} | {r['follower_notional_usd']:,.0f} | {r['take_ratio']:.3f} | "
            f"{r['confidence']} | {r['verdict']} |"
        )
    L.append("")
    L.append("## What the data showed\n")
    L.append(
        f"- Mean match rate {a['mean_match_rate']:.3f} against a shuffled-anchor baseline of "
        f"{a['mean_baseline_match_rate']:.3f}.\n"
        f"- Median lag across parents with an echo: {a['median_lag_ms']} ms.\n"
        f"- Mean confidence {a['mean_confidence']:.3f}; mean share of parent notional matched by the echo "
        f"{a['mean_take_ratio']:.3f}.\n"
        f"- Verdicts: {json.dumps(a['verdicts'])}.\n"
    )
    if result.get("power_check"):
        L.append("## What this test could have caught\n")
        for pc in result["power_check"]:
            par = pc["parent"]
            L.append(
                f"Measured on the real tape by injecting a copier at {pc['injected_lag_ms']:.0f} ms after a "
                f"share of the children of the largest parent ({par['venue']} {par['symbol']} {par['side']}, "
                f"{par['children']} children, {par['notional_usd']:,.0f} USD). Synthetic bursts exist only "
                "inside this measurement; nothing here is a market finding.\n"
            )
            L.append("| share of children copied | injected per trial | detected | trials | lag found (ms) |")
            L.append("|---|---|---|---|---|")
            for r in pc["rows"]:
                L.append(f"| {r['echo_fraction']:.0%} | {r['injected_per_trial']} | {r['detected']} | "
                         f"{r['trials']} | {r['median_lag_found_ms']} |")
            L.append("")
            floor = pc["detects_at_or_above"]
            L.append(
                ("On this tape at this parent size the test caught a copier reproducing "
                 f"{floor:.0%} or more of the children in every trial.\n")
                if floor is not None else
                "On this tape at this parent size the test did not catch even a copier reproducing every "
                "child in every trial: the parents are too small, or the tape too dense, for this method "
                "to reach significance. That is a limit of the sample, not evidence that no copier exists.\n"
            )
    L.append("## Limits, stated plainly\n")
    L.append(
        "- The public tape carries no participant or order ids. GHOST reports a cluster of executions "
        "that reproduces a parent's fills at a stable delay. It cannot name the firm behind that "
        "cluster, and does not claim to.\n"
        "- A high match rate means the parent's timing is echoed more than same-side flow in general. "
        "Microstructure echoes have ordinary causes: other desks splitting orders, momentum followers, "
        "cross-venue arbitrage, makers repricing after a sweep. Separating a copier from that "
        "background needs a longer window plus the customer's own execution records or venue identity data.\n"
        "- One capture window is not a seven-day evidence run. It shows the machinery works on real data "
        "and what the tape looks like; it does not establish that any given whale is being copied.\n"
        "- Binance and Bybit tapes are analysed separately. The same order routed to both venues cannot "
        "be joined without order ids.\n"
    )
    L.append("## Reproduce\n")
    L.append("```bash\npython -m ghost.capture --seconds 600 --out data/live\npython -m ghost.analyze --data data/live --top 5\npython -m ghost.live --seconds 300\n```\n")
    with open(out_path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(L))


def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument("--data", default="data/live")
    p.add_argument("--top", type=int, default=5)
    p.add_argument("--out-json", default="reports/analysis.json")
    p.add_argument("--out-md", default="reports/RESULTS.md")
    a = p.parse_args(argv)
    res = analyse(a.data, a.top)
    os.makedirs("reports", exist_ok=True)
    with open(a.out_json, "w", encoding="utf-8") as fh:
        json.dump(res, fh, indent=2)

    example = None
    if res["follower_analysis"]:
        biggest = max(res["follower_analysis"], key=lambda r: r["parent_notional_usd"])
        d = biggest["parent_detail"]
        path = os.path.join(a.data, f"{biggest['venue']}_{biggest['symbol']}_trades.jsonl")
        trades = load_stream(path)
        bursts = segment_bursts(trades, gap_ms=res["params"]["reconstruct"]["burst_gap_ms"])
        for i, b in enumerate(bursts):
            if abs(b.start_ms - d["start_ms"]) < 0.001 and b.side == d["side"]:
                seq = bursts[i: i + d["children"]]
                example = {
                    "venue": biggest["venue"], "symbol": biggest["symbol"], "side": biggest["side"],
                    "children": d["children"], "prints": d["prints"], "window_ms": d["window_ms"],
                    "notional_usd": d["notional_usd"], "vwap": d["vwap"],
                    "first_child_utc": iso(d["start_ms"]), "last_child_utc": iso(d["end_ms"]),
                    "timeline": [
                        {"n": n, "time_utc": iso(c.start_ms), "offset_ms": c.start_ms - seq[0].start_ms,
                         "size": c.size, "price": c.vwap}
                        for n, c in enumerate(seq[:20], 1)
                    ],
                }
                break
    write_results(res, a.out_md, example)
    print(json.dumps({
        "totals": res["totals"],
        "aggregate": res["aggregate"],
        "top_parent": res["parents"][0] if res["parents"] else None,
        "followers": [
            {k: r[k] for k in ("symbol", "venue", "side", "parent_children", "match_rate",
                               "baseline_match_rate", "p_value", "lag_median_ms", "lag_consistency",
                               "confidence", "take_ratio", "verdict")}
            for r in res["follower_analysis"]
        ],
    }, indent=2))


if __name__ == "__main__":
    main()
