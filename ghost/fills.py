"""Ingestion of a customer's own execution records.

Accepts CSV or JSON. Validates every row and refuses to guess: a row that is
missing a required value is an error, not something to infer. What the file
does not carry is reported, never filled in.

Required per execution: order id, timestamp, side, price, size, venue, symbol.
Optional: parent order id (the venue's or the broker's), liquidity flag.
"""
from __future__ import annotations

import csv
import json
import statistics
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple

REQUIRED = ("order_id", "ts", "side", "price", "size", "venue", "symbol")
ALIASES: Dict[str, Tuple[str, ...]] = {
    "order_id": ("order_id", "orderid", "order", "exec_id", "execid", "cl_ord_id", "clordid"),
    "parent_order_id": ("parent_order_id", "parent_id", "parentorderid", "parent", "parent_ord_id"),
    "ts": ("ts", "timestamp", "time", "exec_time", "exectime", "transact_time", "transacttime", "datetime"),
    "side": ("side", "direction", "buy_sell"),
    "price": ("price", "px", "exec_price"),
    "size": ("size", "qty", "quantity", "sz", "exec_qty", "last_qty"),
    "venue": ("venue", "exchange", "exch", "market"),
    "symbol": ("symbol", "pair", "instrument", "ticker", "product"),
}


class IngestError(Exception):
    def __init__(self, report: "IngestReport"):
        super().__init__("execution file rejected: " + "; ".join(report.errors[:3]))
        self.report = report


@dataclass
class Fill:
    order_id: str
    parent_order_id: Optional[str]
    ts_ms: float
    side: str
    price: float
    size: float
    venue: str
    symbol: str
    row: int = 0

    @property
    def notional(self) -> float:
        return self.price * self.size


@dataclass
class IngestReport:
    path: str = ""
    fmt: str = ""
    rows_read: int = 0
    rows_valid: int = 0
    errors: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    fills: List[Fill] = field(default_factory=list)
    columns_found: List[str] = field(default_factory=list)
    columns_missing: List[str] = field(default_factory=list)
    ts_resolution_ms: Optional[float] = None
    parent_coverage: float = 0.0

    @property
    def ok(self) -> bool:
        return not self.errors and self.rows_valid > 0

    def summary(self) -> dict:
        if not self.fills:
            return {"path": self.path, "format": self.fmt, "rows_read": self.rows_read,
                    "rows_valid": 0, "errors": self.errors, "error_count": len(self.errors),
                    "warnings": self.warnings, "warnings_count": len(self.warnings)}
        ts = sorted(f.ts_ms for f in self.fills)
        deltas = [b - a for a, b in zip(ts, ts[1:]) if b - a > 0]
        venues = sorted({f.venue for f in self.fills})
        symbols = sorted({f.symbol for f in self.fills})
        return {
            "path": self.path, "format": self.fmt,
            "rows_read": self.rows_read, "rows_valid": self.rows_valid,
            "errors": self.errors[:20], "error_count": len(self.errors),
            "warnings": self.warnings, "warnings_count": len(self.warnings),
            "columns_found": self.columns_found, "columns_missing": self.columns_missing,
            "first_ts_utc": datetime.fromtimestamp(ts[0] / 1000, timezone.utc).isoformat(),
            "last_ts_utc": datetime.fromtimestamp(ts[-1] / 1000, timezone.utc).isoformat(),
            "window_s": round((ts[-1] - ts[0]) / 1000.0, 3),
            "venues": venues, "symbols": symbols,
            "orders": len({f.order_id for f in self.fills}),
            "parents_declared": len({f.parent_order_id for f in self.fills if f.parent_order_id}),
            "parent_coverage": round(self.parent_coverage, 3),
            "ts_resolution_ms": self.ts_resolution_ms,
            "median_print_gap_ms": round(statistics.median(deltas), 3) if deltas else None,
        }


def parse_ts(value) -> float:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        x = float(value)
        return x if x > 1e11 else x * 1000.0
    s = str(value).strip()
    if not s:
        raise ValueError("empty timestamp")
    try:
        x = float(s)
        return x if x > 1e11 else x * 1000.0
    except ValueError:
        pass
    iso = s.replace("Z", "+00:00").replace(" ", "T", 1) if s.count(" ") == 1 and "T" not in s else s.replace("Z", "+00:00")
    dt = datetime.fromisoformat(iso)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp() * 1000.0


def _map_columns(fieldnames: List[str]) -> Tuple[Dict[str, str], List[str]]:
    lower = {f.lower().strip(): f for f in fieldnames}
    mapping: Dict[str, str] = {}
    for target, names in ALIASES.items():
        for n in names:
            if n in lower:
                mapping[target] = lower[n]
                break
    missing = [r for r in REQUIRED if r not in mapping]
    return mapping, missing


def load(path: str) -> IngestReport:
    report = IngestReport(path=path)
    with open(path, encoding="utf-8-sig") as fh:
        text = fh.read()
    rows: List[dict] = []
    if path.lower().endswith(".json"):
        report.fmt = "json"
        doc = json.loads(text)
        if isinstance(doc, dict):
            for key in ("executions", "fills", "rows", "data"):
                if key in doc and isinstance(doc[key], list):
                    rows = doc[key]
                    break
            else:
                raise ValueError("JSON has no executions/fills/rows array")
        elif isinstance(doc, list):
            rows = doc
        else:
            raise ValueError("JSON must be a list of executions or an object holding one")
    else:
        report.fmt = "csv"
        reader = csv.DictReader(text.splitlines())
        rows = list(reader)
    if not rows:
        report.errors.append("file contains no execution rows")
        return report

    mapping, missing = _map_columns(list(rows[0].keys()))
    report.columns_found = sorted(mapping.keys())
    report.columns_missing = missing
    if missing:
        report.errors.append(
            "missing required column(s): " + ", ".join(missing) +
            f" (looked for aliases: " + "; ".join(f"{m}={','.join(ALIASES[m])}" for m in missing) + ")"
        )
        return report
    if "parent_order_id" not in mapping:
        report.warnings.append("no parent order id column: parents will be reconstructed, not read")

    seen_order_ids: Dict[str, int] = {}
    for i, raw in enumerate(rows, start=2 if report.fmt == "csv" else 1):
        report.rows_read += 1
        try:
            get = lambda k: raw.get(mapping[k]) if k in mapping else None  # noqa: E731
            order_id = str(get("order_id") or "").strip()
            if not order_id:
                raise ValueError("order_id is empty")
            side_raw = str(get("side") or "").strip().lower()
            side = {"buy": "buy", "b": "buy", "bid": "buy", "sell": "sell", "s": "sell", "ask": "sell"}.get(side_raw)
            if side is None:
                raise ValueError(f"side {side_raw!r} is not buy/sell")
            price = float(str(get("price")).replace(",", ""))
            size = float(str(get("size")).replace(",", ""))
            if price <= 0 or size <= 0:
                raise ValueError("price and size must be positive")
            venue = str(get("venue") or "").strip().lower()
            symbol = str(get("symbol") or "").strip().upper()
            if not venue or not symbol:
                raise ValueError("venue and symbol are required")
            ts_ms = parse_ts(get("ts"))
            parent = get("parent_order_id")
            parent = str(parent).strip() if parent not in (None, "") else None
            if order_id in seen_order_ids:
                report.warnings.append(
                    f"order_id {order_id} appears more than once (rows {seen_order_ids[order_id]} and {i}): "
                    "treated as separate executions of the same order"
                )
            seen_order_ids.setdefault(order_id, i)
            report.fills.append(Fill(order_id=order_id, parent_order_id=parent, ts_ms=ts_ms, side=side,
                                     price=price, size=size, venue=venue, symbol=symbol, row=i))
            report.rows_valid += 1
        except Exception as exc:  # noqa: BLE001
            report.errors.append(f"row {i}: {exc}")

    if not report.fills:
        report.errors.append("no valid execution rows")
        return report

    report.fills.sort(key=lambda f: f.ts_ms)
    ts = sorted(f.ts_ms for f in report.fills)
    deltas = [b - a for a, b in zip(ts, ts[1:]) if b - a > 0]
    report.ts_resolution_ms = round(min(deltas), 3) if deltas else None
    if len(report.fills) >= 2 and not deltas:
        report.errors.append("every execution carries the same timestamp: no sequence to analyse")
    elif report.ts_resolution_ms is not None and report.ts_resolution_ms >= 1000.0:
        report.warnings.append(
            f"finest timestamp gap in this file is {report.ts_resolution_ms:.0f} ms: sub-second lag "
            "detection is not supported by this data, only same-second ordering"
        )
    report.parent_coverage = sum(1 for f in report.fills if f.parent_order_id) / len(report.fills)
    if report.parent_coverage and report.parent_coverage < 1.0:
        report.warnings.append(
            f"only {report.parent_coverage:.1%} of executions carry a parent order id; the rest are "
            "reconstructed from timing, size and price"
        )
    return report
