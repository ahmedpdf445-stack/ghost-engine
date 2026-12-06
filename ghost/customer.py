"""Bring-your-own-fills: run GHOST on a customer's own execution records.

    python -m ghost.customer --fills fills.csv --tape data/live --out reports/BYOF.md
    python -m ghost.customer --fills fills.json --tape tape.jsonl --label "desk 3"

Two channels are tested for every parent order:
  own_fills   - the customer's other child orders in the same window
  market_tape - recorded public tape for the same venue, pair and side

Both use the same lag-spectrum test, the same shuffled-anchor null and the same
reporting, so a negative result is published as loudly as a positive one.
"""
from __future__ import annotations

import argparse
import glob
import json
import os
from datetime import datetime, timezone
from typing import Dict, List, Optional, Sequence, Tuple

from .fills import IngestReport, load as load_fills
from .follower import FollowerParams, FollowerResult, analyse_parent
from .model import Trade
from .reconstruct import Burst, ParentOrder, ReconstructParams, reconstruct_parents, segment_bursts
from .record import load_jsonl

SYNTH_BANNER = (
    "> **SYNTHETIC DATA.** This report was produced from a generated dataset with a planted copier. "
    "It demonstrates the output format only. Nothing in it is a market finding, and no part of it "
    "should be quoted as evidence about any real participant.\n"
)


def iso(ms: float) -> str:
    return datetime.fromtimestamp(ms / 1000.0, timezone.utc).strftime("%Y-%m-%d %H:%M:%S.%f")[:-3] + "Z"


def child_orders(fills) -> Tuple[List[Burst], Dict[str, List[Burst]]]:
    """Group executions into child orders by order id."""
    by_order: Dict[str, List] = {}
    for f in fills:
        by_order.setdefault(f.order_id, []).append(f)
    bursts: List[Burst] = []
    declared: Dict[str, List[Burst]] = {}
    for oid, group in by_order.items():
        group.sort(key=lambda f: f.ts_ms)
        size = sum(f.size for f in group)
        notional = sum(f.notional for f in group)
        b = Burst(venue=group[0].venue, symbol=group[0].symbol, side=group[0].side,
                  start_ms=group[0].ts_ms, end_ms=group[-1].ts_ms, n_prints=len(group),
                  size=size, notional=notional, vwap=notional / size if size else 0.0,
                  price_min=min(f.price for f in group), price_max=max(f.price for f in group))
        bursts.append(b)
        if group[0].parent_order_id:
            declared.setdefault(group[0].parent_order_id, []).append(b)
    return bursts, declared


def build_parents(fills, rp: ReconstructParams) -> Tuple[List[ParentOrder], List[dict]]:
    """Declared parents where the file supplies them; reconstruction only for the rest."""
    bursts, declared = child_orders(fills)
    out: List[ParentOrder] = []
    notes: List[dict] = []
    used = set()
    for pid, children in declared.items():
        children.sort(key=lambda b: b.start_ms)
        used.update(id(c) for c in children)
        if len(children) < 2:
            notes.append({"parent": pid, "reason": "only one child order, not testable",
                          "children": len(children)})
            continue
        size = sum(c.size for c in children)
        notional = sum(c.notional for c in children)
        out.append(ParentOrder(venue=children[0].venue, symbol=children[0].symbol, side=children[0].side,
                               children=children, start_ms=children[0].start_ms, end_ms=children[-1].start_ms,
                               total_size=size, notional=notional, vwap=notional / size if size else 0.0))
    orphans = [b for b in bursts if id(b) not in used]
    if orphans:
        made = []
        for side in ("buy", "sell"):
            seq = [b for b in orphans if b.side == side]
            if len(seq) >= rp.min_children:
                made.extend(reconstruct_parents(seq, rp))
        out.extend(made)
        notes.append({"parent": "(no parent id)", "reason": "reconstructed from timing, size and price",
                      "children": len(orphans)})
    out.sort(key=lambda p: p.start_ms)
    return out, notes


def load_tape(path: str, rp: ReconstructParams) -> Dict[str, List[Burst]]:
    if os.path.isdir(path):
        files = sorted(glob.glob(os.path.join(path, "*_trades.jsonl")))
    elif path.endswith(".jsonl"):
        files = [path]
    else:
        raise SystemExit(f"tape path must be a directory of *_trades.jsonl or a .jsonl file: {path}")
    pools: Dict[str, List[Burst]] = {}
    for f in files:
        trades = [Trade.from_dict(d) for d in load_jsonl(f)]
        trades.sort(key=lambda t: (t.ts_exchange_ms, t.ts_local_ms))
        for b in segment_bursts(trades, rp.burst_gap_ms):
            pools.setdefault(f"{b.venue}:{b.symbol}:{b.side}", []).append(b)
    return pools


def parent_ids(fills, parents: Sequence[ParentOrder]) -> Dict[int, str]:
    """Map each parent object to its declared id, by matching its children's timestamps."""
    by_ts: Dict[Tuple[float, str], str] = {}
    for f in fills:
        if f.parent_order_id:
            by_ts.setdefault((round(f.ts_ms, 3), f.order_id), f.parent_order_id)
    out: Dict[int, str] = {}
    for p in parents:
        pid = "(reconstructed)"
        for c in p.children:
            hit = by_ts.get((round(c.start_ms, 3), "") )
            if hit:
                pid = hit
                break
        out[id(p)] = pid
    return out


def run(fills_path: str, tape_path: Optional[str], label: str = "", synthetic: bool = False,
        rp: ReconstructParams = None, fp: FollowerParams = None) -> dict:
    rp, fp = rp or ReconstructParams(), fp or FollowerParams()
    report: IngestReport = load_fills(fills_path)
    if not report.ok:
        return {"rejected": True, "synthetic": synthetic, "label": label, "ingest": report.summary()}

    parents, notes = build_parents(report.fills, rp)
    tape = load_tape(tape_path, rp) if tape_path else {}
    own_bursts, _ = child_orders(report.fills)

    # declared parent id per child order, so the report can name parents the file named
    oid_parent: Dict[str, str] = {}
    for f in report.fills:
        if f.parent_order_id:
            oid_parent[f.order_id] = f.parent_order_id

    def pid_for(parent: ParentOrder) -> str:
        for c in parent.children:
            for f in report.fills:
                if f.order_id and abs(f.ts_ms - c.start_ms) < 1e-6 and f.parent_order_id:
                    return f.parent_order_id
        return "(reconstructed)"

    rows = []
    for parent in parents:
        key = f"{parent.venue}:{parent.symbol}:{parent.side}"
        pid = pid_for(parent)
        own_pool = [b for b in own_bursts if b not in parent.children
                    and b.venue == parent.venue and b.symbol == parent.symbol and b.side == parent.side]
        rows.append(_row(pid, "own_fills", parent, analyse_parent(parent, own_pool, fp)))
        if tape:
            rows.append(_row(pid, "market_tape", parent, analyse_parent(parent, tape.get(key, []), fp)))

    found = any(r["verdict"] == "reproducing cluster found" for r in rows)
    return {
        "rejected": False, "label": label, "synthetic": synthetic,
        "ingest": report.summary(),
        "parents": [{
            "parent_id": pid_for(p), "venue": p.venue, "symbol": p.symbol, "side": p.side,
            "children": p.n_children, "prints": p.prints, "window_ms": round(p.duration_ms, 1),
            "notional_usd": round(p.notional, 2), "vwap": round(p.vwap, 4),
            "size_cohesion": round(p.size_cohesion, 3),
            "start_utc": iso(p.start_ms), "end_utc": iso(p.end_ms),
        } for p in parents],
        "notes": notes,
        "tests": rows,
        "verdict": "FOUND" if found else "NOT FOUND",
        "counts": {
            "parents": len(parents),
            "parents_tested": len({r["parent_id"] for r in rows}),
            "tests": len(rows),
            "candidates_considered": sum(r["candidates_considered"] for r in rows),
            "rejected_as_chance": sum(1 for r in rows if r["verdict"] != "reproducing cluster found"),
        },
    }


def _row(pid: str, channel: str, parent: ParentOrder, res: FollowerResult) -> dict:
    return {
        "parent_id": pid, "channel": channel,
        "symbol": parent.symbol, "venue": parent.venue, "side": parent.side,
        "children": parent.n_children,
        "match_rate": round(res.match_rate, 3), "matched": res.matched,
        "baseline_match_rate": round(res.baseline_match_rate, 3), "p_value": res.p_value,
        "lag_peak_ms": res.lag_peak_ms,
        "lag_median_ms": None if res.lag_median_ms is None else round(res.lag_median_ms, 1),
        "lag_iqr_ms": None if res.lag_p25_ms is None else round(res.lag_p75_ms - res.lag_p25_ms, 1),
        "lag_consistency": None if res.consistency is None else round(res.consistency, 3),
        "confidence": res.confidence, "candidates_considered": res.candidates_considered,
        "take_ratio": round(res.take_ratio, 3), "verdict": res.verdict, "deltas": res.deltas,
    }


def write_report(result: dict, out_path: str, label: str = "", command: str = "") -> None:
    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
    L: List[str] = []
    title = "CUSTOMER REPORT" if not result.get("synthetic") else "CUSTOMER REPORT - SYNTHETIC DEMO"
    L.append(f"# GHOST {title}" + (f" - {label}" if label else ""))
    L.append("")
    if result.get("synthetic"):
        L.append(SYNTH_BANNER)
    if result.get("rejected"):
        ing = result["ingest"]
        L.append("## File rejected - nothing was analysed\n")
        L.append(f"`{ing.get('path')}` was not accepted: {ing.get('rows_valid', 0)} valid rows, "
                 f"{ing.get('error_count', 0)} problems.\n")
        L.append("| row | problem |")
        L.append("|---|---|")
        for e in ing.get("errors", []):
            head, _, tail = e.partition(":")
            where = head.replace("row ", "").strip() or "file"
            if not where.isdigit():
                where = "file"
            L.append(f"| {where} | {tail.strip()} |")
        L.append("")
        L.append("Nothing is inferred to fill a gap. Fix the file and run again.\n")
        open(out_path, "w", encoding="utf-8").write("\n".join(L))
        return

    ing, cnt = result["ingest"], result["counts"]
    L.append("## What was ingested\n")
    L.append(f"- file: `{ing['path']}` ({ing['format']})")
    L.append(f"- rows: {ing['rows_read']} read, {ing['rows_valid']} valid, {ing.get('error_count', 0)} errors")
    L.append(f"- executions: {ing['orders']} distinct order ids, {ing['parents_declared']} declared parent "
             f"orders ({ing['parent_coverage']:.0%} of executions carry a parent id)")
    L.append(f"- window: {ing['first_ts_utc']} to {ing['last_ts_utc']} ({ing['window_s']:.1f} s)")
    L.append(f"- venues: {', '.join(ing['venues'])}; pairs: {', '.join(ing['symbols'])}")
    L.append(f"- timestamp resolution: finest gap {ing['ts_resolution_ms']} ms, median print gap "
             f"{ing.get('median_print_gap_ms')} ms")
    if ing.get("warnings"):
        L.append("")
        L.append("Warnings (reported, not guessed around):")
        for w in ing["warnings"]:
            L.append(f"- {w}")
    L.append("")
    L.append("## Parents found\n")
    L.append("| parent | venue | pair | side | children | prints | window ms | notional USD | size cohesion |")
    L.append("|---|---|---|---|---|---|---|---|---|")
    for p in result["parents"]:
        L.append(f"| {p['parent_id']} | {p['venue']} | {p['symbol']} | {p['side']} | {p['children']} | "
                 f"{p['prints']} | {p['window_ms']} | {p['notional_usd']:,.0f} | {p['size_cohesion']} |")
    L.append("")
    if result["notes"]:
        for n in result["notes"]:
            L.append(f"- {n['parent']}: {n['reason']} ({n['children']} executions)")
        L.append("")
    L.append("## Follower test\n")
    L.append("Lag spectrum 0-1000 ms in 1 ms bins; match rate at the peak lag; 200 shuffled-anchor nulls "
             "drawn from the same pool and side, with the p-value taken against the best lag anywhere in "
             "each shuffle. Lag consistency is the share of matched children within 2 ms of the median delay.\n")
    L.append("| parent | channel | pair | side | children | candidates seen | match rate | baseline | p | "
             "lag median ms | lag IQR ms | consistency | confidence | verdict |")
    L.append("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for r in result["tests"]:
        L.append(f"| {r['parent_id']} | {r['channel']} | {r['symbol']} | {r['side']} | {r['children']} | "
                 f"{r['candidates_considered']} | {r['match_rate']:.3f} | {r['baseline_match_rate']:.3f} | "
                 f"{r['p_value']} | {r['lag_median_ms']} | {r['lag_iqr_ms']} | {r['lag_consistency']} | "
                 f"{r['confidence']} | {r['verdict']} |")
    L.append("")
    L.append("### Lag distribution (matched echoes, all tests)\n")
    buckets = [(0, 5), (5, 10), (10, 25), (25, 50), (50, 100), (100, 250), (250, 500), (500, 1000)]
    deltas = [d for r in result["tests"] for d in r.get("deltas", [])]
    L.append("| lag band (ms) | echoes |")
    L.append("|---|---|")
    for lo, hi in buckets:
        L.append(f"| {lo}-{hi} | {sum(1 for d in deltas if lo <= d < hi)} |")
    L.append(f"| total | {len(deltas)} |")
    L.append("")
    L.append("## Verdict\n")
    if result["verdict"] == "FOUND":
        hits = [r for r in result["tests"] if r["verdict"] == "reproducing cluster found"]
        L.append(f"**FOUND.** {len(hits)} of {cnt['tests']} tests show a cluster reproducing the parent's "
                 "fills at a stable delay beyond the same-pool baseline.\n")
        for h in hits:
            L.append(f"- {h['parent_id']} / {h['channel']}: match rate {h['match_rate']:.2f}, lag "
                     f"{h['lag_median_ms']} ms, p={h['p_value']}, consistency {h['lag_consistency']}, "
                     f"share of parent taken {h['take_ratio']:.2f}")
        L.append("")
    else:
        L.append(f"**NOT FOUND.** {cnt['tests']} tests across {cnt['parents_tested']} parent orders; no "
                 "cluster reproduced a parent's fills at a stable delay beyond what the same pool produces "
                 "by chance. The negative result is the result.\n")
    L.append(f"- parents found: {cnt['parents']}")
    L.append(f"- tests run: {cnt['tests']} (own fills and market tape for each parent)")
    L.append(f"- candidate echoes considered: {cnt['candidates_considered']}")
    L.append(f"- tests rejected as chance: {cnt['rejected_as_chance']}")
    L.append("")
    L.append("## False-positive control\n")
    L.append("Every p-value above comes from re-running the whole procedure on shuffled anchor sets drawn "
             "from the same pool, with the null taking the best lag anywhere in each shuffle. That is what "
             "stops 1000 lag bins from manufacturing a hit. A test showing a match rate above baseline but "
             "a p-value near 1.0 is the case this control exists to reject, and those cases appear above "
             "as rejected.\n")
    L.append("## Limits\n")
    L.append("- A parent order here is the customer's own grouping: declared parent ids where the venue or "
             "broker supplied them, reconstruction where they did not. The report says which was used.\n")
    L.append("- On the market-tape channel the copier is an anonymous cluster of public executions, not a "
             "named firm. On the own-fills channel it is another of the customer's own orders, which is how "
             "a rogue desk or a duplicated strategy shows up.\n")
    L.append("- NOT FOUND means this window does not evidence copying; it does not prove absence. The power "
             "of the test depends on how many children a parent has and how dense the pool is.\n")
    if command:
        L.append("## Reproduce\n")
        L.append(f"```bash\n{command}\n```")
    open(out_path, "w", encoding="utf-8").write("\n".join(L))


def main(argv=None):
    p = argparse.ArgumentParser(description="GHOST bring-your-own-fills")
    p.add_argument("--fills", required=True, help="CSV or JSON execution report")
    p.add_argument("--tape", default=None, help="capture dir or trades JSONL covering the same window")
    p.add_argument("--out", default="reports/BYOF.md")
    p.add_argument("--json-out", default=None)
    p.add_argument("--label", default="")
    p.add_argument("--synthetic", action="store_true", help="mark every artefact as synthetic")
    a = p.parse_args(argv)

    result = run(a.fills, a.tape, label=a.label, synthetic=a.synthetic)
    cmd = (f"python3 -m ghost.customer --fills {a.fills}"
           + (f" --tape {a.tape}" if a.tape else "")
           + (f" --label '{a.label}'" if a.label else "")
           + (" --synthetic" if a.synthetic else ""))
    write_report(result, a.out, a.label, cmd)
    if a.json_out:
        with open(a.json_out, "w", encoding="utf-8") as fh:
            json.dump(result, fh, indent=2)
    if result.get("rejected"):
        print(json.dumps(result["ingest"], indent=2))
        raise SystemExit(2)
    print(json.dumps({"verdict": result["verdict"], "counts": result["counts"],
                      "parents": [{"id": p["parent_id"], "children": p["children"],
                                   "notional_usd": p["notional_usd"]} for p in result["parents"]],
                      "tests": [{k: t[k] for k in ("parent_id", "channel", "match_rate",
                                                   "baseline_match_rate", "p_value", "lag_median_ms",
                                                   "lag_consistency", "verdict")}
                                for t in result["tests"]]}, indent=2))


if __name__ == "__main__":
    main()
