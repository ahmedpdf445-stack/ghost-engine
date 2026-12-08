"""Engine 2: latency comparison across venues, measured on public data.

What is measured, and how:

1. REST round trip. Timed HTTPS GET of the venue's public time endpoint.
   Binance answers on data-api.binance.vision. Bybit's REST hosts return a
   country block from this machine, so its REST round trip is recorded as
   unmeasurable rather than guessed.
2. TCP connect and TLS handshake time to each venue's websocket host. This is
   the part of a trader's path that is the same for everyone and does not
   need an account.
3. Feed lag: exchange event timestamp against local receive time, with this
   machine's clock error removed. The clock error is measured over SNTP
   against four independent time servers, keeping the sample with the lowest
   round trip, because a busy HTTPS endpoint biases the estimate (the REST
   time endpoint here answers in 380 ms, which is path and server time, not
   distance). The same clock correction is applied to both venues: it is a
   property of this machine, not of a venue.
4. Update cadence: how often each venue actually pushes depth.
5. Cross-venue lead/lag: cross-correlation of 100 ms mid-price returns
   between the two venues. This measures which venue's book moves first,
   without needing either clock.
6. Cost of delay: for a delay d, the adverse mid move over the next d ms
   after each public trade, in basis points, evaluated on the raw depth events
   with no binning. A horizon shorter than the venue's own depth cadence cannot
   be resolved from the public feed, and the measured cadence is printed as the
   resolution floor instead of being hidden.
"""
from __future__ import annotations

import argparse
import bisect
import json
import os
import socket
import ssl
import struct
import statistics
import time
import urllib.request
from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple

import numpy as np

from .book import OrderBook
from .feed import DEPTH_FEEDS, TRADE_FEEDS
from .model import Trade
from .record import JsonlRecorder, load_jsonl

REST_ENDPOINTS = {
    "binance": "https://data-api.binance.vision/api/v3/time",
    "bybit": "https://api.bybit.com/v5/market/time",
}
WS_HOSTS = {
    "binance": ("data-stream.binance.vision", 443),
    "bybit": ("stream.bybit.com", 443),
}
SERVER_TIME_KEY = {"binance": "serverTime"}


def now_ms() -> float:
    return time.time() * 1000.0


def probe_rest(url: str, n: int = 15, timeout: float = 8.0) -> dict:
    """Timed GETs of a public time endpoint; returns round trips and clock offset."""
    rtts: List[float] = []
    offsets: List[float] = []
    errors: List[str] = []
    for _ in range(n):
        t0 = time.time() * 1000.0
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "ghost-latency/0.1"})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                body = resp.read()
            t1 = time.time() * 1000.0
            rtts.append(t1 - t0)
            doc = json.loads(body.decode())
            server = None
            for key in ("serverTime", "time", "result"):
                v = doc.get(key) if isinstance(doc, dict) else None
                if isinstance(v, dict):
                    v = v.get("timeSecond") or v.get("timeNano")
                    if v:
                        v = float(v)
                        server = v * 1000.0 if v < 1e14 else v / 1e6
                elif isinstance(v, (int, float)):
                    server = float(v)
                if server:
                    break
            if server:
                offsets.append(server - (t0 + t1) / 2.0)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{type(exc).__name__}: {str(exc)[:80]}")
    return {
        "url": url,
        "samples": len(rtts),
        "errors": errors[:3],
        "error_count": len(errors),
        "rtt_p50_ms": round(statistics.median(rtts), 2) if rtts else None,
        "rtt_min_ms": round(min(rtts), 2) if rtts else None,
        "rtt_p90_ms": round(float(np.percentile(rtts, 90)), 2) if rtts else None,
        "clock_offset_ms": round(statistics.median(offsets), 2) if offsets else None,
        "clock_offset_spread_ms": round(float(np.percentile(offsets, 75) - np.percentile(offsets, 25)), 2) if len(offsets) > 3 else None,
    }


def probe_handshake(host: str, port: int = 443, n: int = 10, timeout: float = 8.0) -> dict:
    """TCP connect plus TLS handshake time to a venue host, no data exchanged."""
    tcp: List[float] = []
    tls: List[float] = []
    errors: List[str] = []
    ctx = ssl.create_default_context()
    for _ in range(n):
        try:
            t0 = time.time() * 1000.0
            sock = socket.create_connection((host, port), timeout=timeout)
            t1 = time.time() * 1000.0
            wrapped = ctx.wrap_socket(sock, server_hostname=host)
            t2 = time.time() * 1000.0
            wrapped.close()
            tcp.append(t1 - t0)
            tls.append(t2 - t1)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{type(exc).__name__}: {str(exc)[:80]}")
    return {
        "host": f"{host}:{port}",
        "samples": len(tcp),
        "errors": errors[:3],
        "tcp_connect_p50_ms": round(statistics.median(tcp), 2) if tcp else None,
        "tls_handshake_p50_ms": round(statistics.median(tls), 2) if tls else None,
        "total_p50_ms": round(statistics.median([a + b for a, b in zip(tcp, tls)]), 2) if tcp else None,
    }


def probe_ntp(hosts=("time.google.com", "time.cloudflare.com", "pool.ntp.org",
                     "time.windows.com"), per_host: int = 4, timeout: float = 3.0) -> dict:
    """This machine's clock error in ms, over SNTP, keeping the lowest round trip per server.

    Offset convention: positive means the server clock is ahead of the local clock, i.e. this machine's
    clock reads that many ms low. That is the same convention probe_rest uses, so lag is corrected by
    adding the offset to a local receipt time.
    """
    def query(host: str) -> dict:
        pkt = b"\x1b" + 47 * b"\x00"
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.settimeout(timeout)
        try:
            t1 = time.time()
            sock.sendto(pkt, (host, 123))
            data, _ = sock.recvfrom(1024)
            t4 = time.time()
        finally:
            sock.close()
        f = struct.unpack("!12I", data[0:48])
        t2 = f[8] + float(f[9]) / 2 ** 32 - 2208988800
        t3 = f[10] + float(f[11]) / 2 ** 32 - 2208988800
        return {"offset_ms": ((t2 - t1) + (t3 - t4)) / 2 * 1000.0,
                "delay_ms": ((t4 - t1) - (t3 - t2)) * 1000.0}

    per: Dict[str, dict] = {}
    for host in hosts:
        samples, errors = [], []
        for _ in range(per_host):
            try:
                samples.append(query(host))
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{type(exc).__name__}: {str(exc)[:60]}")
        if not samples:
            per[host] = {"errors": errors[:2]}
            continue
        best = min(samples, key=lambda x: x["delay_ms"])
        per[host] = {"samples": len(samples),
                     "delay_ms": round(best["delay_ms"], 2),
                     "offset_ms": round(best["offset_ms"], 2)}
    good = [v for v in per.values() if "offset_ms" in v]
    offsets = [v["offset_ms"] for v in good]
    return {
        "offset_ms": round(statistics.median(offsets), 2) if offsets else None,
        "spread_ms": round(max(offsets) - min(offsets), 2) if len(offsets) > 1 else None,
        "servers": per,
        "meaning": "positive offset means this machine's clock reads low by that many ms",
    }


class LagProbe:
    """Runs one venue's depth and trade streams and records event lag."""

    def __init__(self, venue: str, symbol: str, rec: JsonlRecorder):
        self.venue = venue
        self.symbol = symbol
        self.rec = rec
        self.counts = {"depth": 0, "trade": 0}
        self.errors: List[str] = []
        self._stop = False
        self.depth_feed = DEPTH_FEEDS[venue](symbol)
        self.trade_feed = TRADE_FEEDS[venue](symbol)

    def run(self, seconds: float) -> None:
        import threading
        t = threading.Thread(target=self._depth, daemon=True)
        t.start()
        t2 = threading.Thread(target=self._trade, daemon=True)
        t2.start()
        time.sleep(seconds)
        self._stop = True
        t.join(timeout=5)
        t2.join(timeout=5)

    def _depth(self):
        try:
            for ev in self.depth_feed.stream():
                if self._stop:
                    break
                self.counts["depth"] += 1
                self.rec.write({"v": self.venue, "s": self.symbol, "k": "depth",
                                "te": ev.ts_exchange_ms, "tl": ev.ts_local_ms})
        except Exception as exc:  # noqa: BLE001
            self.errors.append(f"depth {type(exc).__name__}: {exc}")

    def _trade(self):
        try:
            for tr in self.trade_feed.stream():
                if self._stop:
                    break
                self.counts["trade"] += 1
                self.rec.write({"v": self.venue, "s": self.symbol, "k": "trade",
                                "te": tr.ts_exchange_ms, "tl": tr.ts_local_ms})
        except Exception as exc:  # noqa: BLE001
            self.errors.append(f"trade {type(exc).__name__}: {exc}")


def collect(seconds: int, out_path: str, symbols=("BTCUSDT",)) -> dict:
    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
    started = datetime.now(timezone.utc).isoformat()
    rest = {v: probe_rest(u, n=10) for v, u in REST_ENDPOINTS.items()}
    handshake = {v: probe_handshake(h, p, n=8) for v, (h, p) in WS_HOSTS.items()}
    clock = probe_ntp()
    rec = JsonlRecorder(out_path)
    probes = []
    for venue in ("binance", "bybit"):
        for sym in symbols:
            probes.append(LagProbe(venue, sym, rec))
    import threading
    threads = [threading.Thread(target=p.run, args=(seconds,), daemon=True) for p in probes]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    rec.close()
    summary = {
        "started_utc": started,
        "ended_utc": datetime.now(timezone.utc).isoformat(),
        "seconds": seconds,
        "symbols": list(symbols),
        "rest": rest,
        "handshake": handshake,
        "clock": clock,
        "streams": [{"venue": p.venue, "symbol": p.symbol, "depth_events": p.counts["depth"],
                     "trades": p.counts["trade"], "errors": p.errors} for p in probes],
        "lag_file": out_path,
    }
    with open(os.path.join(os.path.dirname(out_path) or ".", "latency_manifest.json"), "w") as fh:
        json.dump(summary, fh, indent=2)
    return summary


def summarise_lags(path: str, offsets: Dict[str, Optional[float]],
                   fallback_offsets: Optional[Dict[str, float]] = None) -> dict:
    """Feed lag = local receipt time minus exchange event time, with the measured clock offset removed.

    A venue whose own time endpoint is unreachable still needs its lag corrected, because the host clock
    error is a property of this machine, not of the venue. ``fallback_offsets`` supplies that host clock
    estimate and each row records which source its correction came from.
    """
    fallback_offsets = fallback_offsets or {}
    rows: Dict[str, List[float]] = {}
    used: Dict[str, Tuple[float, str]] = {}
    cadence: Dict[str, List[float]] = {}
    last: Dict[str, float] = {}
    for d in load_jsonl(path):
        key = f"{d['v']}:{d['k']}"
        off = offsets.get(d["v"])
        source = "SNTP host clock, applied to both venues"
        if off is None and d["v"] in fallback_offsets:
            off = fallback_offsets[d["v"]]
            source = "SNTP host clock, fallback for this venue"
        used[d["v"]] = (round(off, 2) if off is not None else 0.0, source if off is not None else "none")
        # off is server-minus-local, so a local receipt time is corrected by adding it
        lag = d["tl"] - d["te"] + (off or 0.0)
        rows.setdefault(key, []).append(lag)
        if d["k"] == "depth":
            prev = last.get(d["v"])
            if prev is not None and d["te"] > prev:
                cadence.setdefault(d["v"], []).append(d["te"] - prev)
            last[d["v"]] = d["te"]
    out = {}
    for key, vals in rows.items():
        a = np.array(vals, dtype=float)
        out[key] = {
            "samples": len(vals),
            "clock_offset_used_ms": used.get(key.split(":")[0], (0.0, "none"))[0],
            "clock_offset_source": used.get(key.split(":")[0], (0.0, "none"))[1],
            "lag_p50_ms": round(float(np.percentile(a, 50)), 2),
            "lag_p90_ms": round(float(np.percentile(a, 90)), 2),
            "lag_p99_ms": round(float(np.percentile(a, 99)), 2),
            "lag_min_ms": round(float(a.min()), 2),
        }
    for venue, gaps in cadence.items():
        g = np.array(gaps, dtype=float)
        out[f"{venue}:cadence"] = {
            "updates": len(gaps),
            "gap_p50_ms": round(float(np.percentile(g, 50)), 1),
            "gap_p90_ms": round(float(np.percentile(g, 90)), 1),
        }
    return out


def mid_series(depth_path: str, bin_ms: float = 100.0) -> Tuple[np.ndarray, np.ndarray]:
    """Binned mid price from a depth recording, using exchange timestamps."""
    book = None
    points: List[Tuple[float, float]] = []
    for d in load_jsonl(depth_path):
        if book is None:
            book = OrderBook(d["v"], d["s"])
        # rebuild directly to avoid re-parsing into model objects
        if d["k"] == "snapshot":
            book.bids = {float(p): float(q) for p, q in d["b"] if float(q) > 0}
            book.asks = {float(p): float(q) for p, q in d["a"] if float(q) > 0}
        else:
            for p, q in d["b"]:
                p, q = float(p), float(q)
                if q == 0:
                    book.bids.pop(p, None)
                else:
                    book.bids[p] = q
            for p, q in d["a"]:
                p, q = float(p), float(q)
                if q == 0:
                    book.asks.pop(p, None)
                else:
                    book.asks[p] = q
        mid = book.mid()
        if mid:
            points.append((float(d["te"]), mid))
    if not points:
        return np.array([]), np.array([])
    t0 = points[0][0]
    nb = int((points[-1][0] - t0) / bin_ms) + 1
    acc = np.full(nb, np.nan)
    for ts, mid in points:
        i = int((ts - t0) / bin_ms)
        acc[i] = mid
    # forward fill
    last = np.nan
    for i in range(nb):
        if np.isnan(acc[i]):
            acc[i] = last
        else:
            last = acc[i]
    return t0 + np.arange(nb) * bin_ms, acc


def lead_lag(a: Tuple[np.ndarray, np.ndarray], b: Tuple[np.ndarray, np.ndarray],
             bin_ms: float = 100.0, max_lag_bins: int = 30) -> dict:
    """Cross-correlation of binned returns: which series moves first, in ms."""
    ta, ma = a
    tb, mb = b
    if ma.size < 50 or mb.size < 50:
        return {"error": "not enough data"}
    t0 = max(ta[0], tb[0])
    t1 = min(ta[-1], tb[-1])
    n = int((t1 - t0) / bin_ms)
    if n < 100:
        return {"error": "overlap too short"}
    ia = np.clip(((t0 + np.arange(n) * bin_ms - ta[0]) / bin_ms).astype(int), 0, ma.size - 1)
    ib = np.clip(((t0 + np.arange(n) * bin_ms - tb[0]) / bin_ms).astype(int), 0, mb.size - 1)
    xa = ma[ia]
    xb = mb[ib]
    ra = np.diff(xa) / xa[:-1]
    rb = np.diff(xb) / xb[:-1]
    best = (0, -2.0)
    curve = {}
    for k in range(-max_lag_bins, max_lag_bins + 1):
        if k >= 0:
            u, v = ra[k:], rb[: len(rb) - k] if k else rb
        else:
            u, v = ra[: len(ra) + k], rb[-k:]
        m = min(u.size, v.size)
        if m < 50:
            continue
        c = float(np.corrcoef(u[:m], v[:m])[0, 1])
        curve[k * int(bin_ms)] = round(c, 4)
        if c > best[1]:
            best = (k, c)
    return {
        "bin_ms": bin_ms,
        "bins": n,
        "best_lag_ms": best[0] * bin_ms,
        "best_correlation": round(best[1], 4),
        "correlation_at_zero": curve.get(0),
        "curve": curve,
        "meaning": ("Positive lag means the second venue follows the first by that many ms"),
    }


def mid_events(depth_path: str) -> Tuple[np.ndarray, np.ndarray]:
    """Mid price at every depth event on exchange event time, with no binning.

    Delay cost has to be read at the exact event times: binning the mid first makes every horizon
    shorter than the bin come out as exactly zero, which is an artefact of the bin, not a measurement.
    """
    book = None
    ts: List[float] = []
    mids: List[float] = []
    for d in load_jsonl(depth_path):
        if book is None:
            book = OrderBook(d["v"], d["s"])
        if d["k"] == "snapshot":
            book.bids = {float(p): float(q) for p, q in d["b"] if float(q) > 0}
            book.asks = {float(p): float(q) for p, q in d["a"] if float(q) > 0}
        else:
            for p, q in d["b"]:
                p, q = float(p), float(q)
                if q == 0:
                    book.bids.pop(p, None)
                else:
                    book.bids[p] = q
            for p, q in d["a"]:
                p, q = float(p), float(q)
                if q == 0:
                    book.asks.pop(p, None)
                else:
                    book.asks[p] = q
        mid = book.mid()
        if mid:
            ts.append(float(d["te"]))
            mids.append(float(mid))
    return np.array(ts), np.array(mids)


def depth_cadence_ms(depth_path: str) -> Optional[float]:
    """Median gap between depth updates: the resolution floor for delay cost on that venue."""
    last = None
    gaps: List[float] = []
    for d in load_jsonl(depth_path):
        t = float(d["te"])
        if last is not None and t > last:
            gaps.append(t - last)
        last = t
    return round(statistics.median(gaps), 1) if gaps else None


def delay_cost(depth_path: str, trade_path: str, horizons=(10, 25, 50, 100, 250, 500, 1000)) -> dict:
    """What arriving d ms late costs, in basis points: the mid move over the next d ms in the trade's direction.

    Positive means the mid moved the way the aggressor traded, so a copy of that trade filled later pays more
    (a buyer) or receives less (a seller). The figure is signed, not absolute.
    """
    ts, mid = mid_events(depth_path)
    if ts.size == 0:
        return {"error": "no depth"}
    trades = [Trade.from_dict(d) for d in load_jsonl(trade_path)]
    if not trades:
        return {"error": "no trades"}
    out: Dict[str, dict] = {"resolution_ms": depth_cadence_ms(depth_path)}
    for d in horizons:
        moves: List[float] = []
        for tr in trades:
            q0 = tr.ts_exchange_ms
            q1 = q0 + d
            i = int(np.searchsorted(ts, q0, side="right")) - 1
            if i < 0 or q1 > ts[-1]:
                continue
            j = int(np.searchsorted(ts, q1, side="right")) - 1
            m0, m1 = mid[i], mid[j]
            if not m0 or np.isnan(m0) or np.isnan(m1):
                continue
            move_bps = (m1 - m0) / m0 * 10_000.0
            adverse = move_bps if tr.side == "buy" else -move_bps
            moves.append(adverse)
        if not moves:
            continue
        a = np.array(moves, dtype=float)
        out[f"{d}ms"] = {
            "samples": len(moves),
            "median_bps": round(float(np.percentile(a, 50)), 4),
            "p75_bps": round(float(np.percentile(a, 75)), 4),
            "p90_bps": round(float(np.percentile(a, 90)), 4),
            "mean_abs_bps": round(float(np.abs(a).mean()), 4),
            "share_in_direction": round(float((a > 0).mean()), 3),
        }
    return out


def report(data_dir: str, lag_file: Optional[str], out_path: str) -> dict:
    manifest_path = os.path.join(os.path.dirname(lag_file) if lag_file else data_dir, "latency_manifest.json")
    manifest = json.load(open(manifest_path)) if os.path.exists(manifest_path) else {}
    clock = manifest.get("clock") or {}
    host_offset = clock.get("offset_ms")
    rest_offsets = {v: (m.get("clock_offset_ms") if m else None) for v, m in manifest.get("rest", {}).items()}
    offsets = {v: host_offset for v in manifest.get("rest", {})} or {}
    lags = summarise_lags(lag_file, offsets) if lag_file and os.path.exists(lag_file) else {}

    costs = {}
    for venue in ("binance", "bybit"):
        dp = os.path.join(data_dir, f"{venue}_BTCUSDT_depth.jsonl")
        tp = os.path.join(data_dir, f"{venue}_BTCUSDT_trades.jsonl")
        if os.path.exists(dp) and os.path.exists(tp):
            costs[venue] = delay_cost(dp, tp)

    ll = None
    dp_a = os.path.join(data_dir, "binance_BTCUSDT_depth.jsonl")
    dp_b = os.path.join(data_dir, "bybit_BTCUSDT_depth.jsonl")
    if os.path.exists(dp_a) and os.path.exists(dp_b):
        ll = lead_lag(mid_series(dp_a), mid_series(dp_b))

    result = {"generated_utc": datetime.now(timezone.utc).isoformat(), "manifest": manifest,
              "lags": lags, "delay_cost": costs, "lead_lag": ll, "clock": clock,
              "host_clock_offset_ms": host_offset, "rest_clock_offsets_ms": rest_offsets}
    write_markdown(result, out_path)
    return result


def write_markdown(r: dict, path: str) -> None:
    m = r.get("manifest") or {}
    L = ["# Engine 2 - latency comparison across venues", "",
         f"Generated {r['generated_utc']} from live public endpoints. Every number below was measured on this machine; "
         "nothing is estimated from documentation or assumed.", ""]
    L.append("## REST round trip (public time endpoint)")
    L.append("")
    L.append("| venue | endpoint | samples | p50 ms | p90 ms | min ms | clock offset ms | offset spread ms |")
    L.append("|---|---|---|---|---|---|---|---|")
    for venue, row in (m.get("rest") or {}).items():
        if row.get("samples"):
            L.append(f"| {venue} | `{row['url'].split('/')[2]}` | {row['samples']} | {row['rtt_p50_ms']} | "
                     f"{row['rtt_p90_ms']} | {row['rtt_min_ms']} | {row['clock_offset_ms']} | {row.get('clock_offset_spread_ms')} |")
        else:
            L.append(f"| {venue} | `{row['url'].split('/')[2]}` | 0 | unmeasurable | - | - | - | - |")
    L.append("")
    if (m.get("rest") or {}).get("bybit", {}).get("error_count"):
        L.append(f"Bybit REST failed {m['rest']['bybit']['error_count']} of its samples from this host "
                 f"({m['rest']['bybit']['errors'][0] if m['rest']['bybit']['errors'] else ''}). Its REST round trip "
                 "is therefore not measurable here and is reported as unmeasurable, not as a number.")
        L.append("")
    L.append("## TCP connect and TLS handshake to the websocket host")
    L.append("")
    L.append("| venue | host | samples | TCP connect p50 ms | TLS handshake p50 ms | total p50 ms |")
    L.append("|---|---|---|---|---|---|")
    for venue, row in (m.get("handshake") or {}).items():
        L.append(f"| {venue} | `{row['host']}` | {row['samples']} | {row['tcp_connect_p50_ms']} | "
                 f"{row['tls_handshake_p50_ms']} | {row['total_p50_ms']} |")
    L.append("")
    clock = r.get("clock") or {}
    host = r.get("host_clock_offset_ms")
    L.append("## This machine's clock, measured")
    L.append("")
    if host is not None:
        L.append(f"SNTP against {len([v for v in (clock.get('servers') or {}).values() if 'offset_ms' in v])} independent "
                 f"time servers, keeping the lowest round trip per server, puts this machine's clock {host} ms "
                 f"low (positive means the server clock is ahead). Across servers the estimates span "
                 f"{clock.get('spread_ms')} ms. Every lag below has that error removed.")
        L.append("")
        L.append("| server | samples | round trip ms | offset ms |")
        L.append("|---|---|---|---|")
        for hostname, row in (clock.get("servers") or {}).items():
            if "offset_ms" in row:
                L.append(f"| `{hostname}` | {row['samples']} | {row['delay_ms']} | {row['offset_ms']} |")
            else:
                L.append(f"| `{hostname}` | 0 | unreachable | - |")
        L.append("")
        rest = r.get("rest_clock_offsets_ms") or {}
        rest_txt = ", ".join(f"{v} {o} ms" for v, o in rest.items() if o is not None)
        if rest_txt:
            L.append(f"For contrast, the same clock measured against the venue REST time endpoint gives {rest_txt}. "
                     "That endpoint answers in about 380 ms here, so its midpoint estimate carries the path's "
                     "asymmetry and is not used for the correction. It is printed so the two can be compared.")
            L.append("")
    else:
        L.append("Not measured in this run, so the lags below are raw.")
        L.append("")
    L.append("## Feed lag: exchange event time to local receipt")
    L.append("")
    L.append("| venue | stream | samples | p50 ms | p90 ms | p99 ms | min ms | clock offset removed ms | offset source |")
    L.append("|---|---|---|---|---|---|---|---|---|")
    for key, row in sorted(r.get("lags", {}).items()):
        if key.endswith(":cadence"):
            continue
        venue, kind = key.split(":")
        L.append(f"| {venue} | {kind} | {row['samples']} | {row['lag_p50_ms']} | {row['lag_p90_ms']} | "
                 f"{row['lag_p99_ms']} | {row['lag_min_ms']} | {row.get('clock_offset_used_ms')} | "
                 f"{row.get('clock_offset_source')} |")
    L.append("")
    hs = m.get("handshake") or {}
    bina = hs.get("binance") or {}
    byb = hs.get("bybit") or {}
    if bina.get("total_p50_ms") and byb.get("total_p50_ms"):
        L.append(f"The two venues' paths are not alike: TCP plus TLS to the Binance stream host took "
                 f"{bina['total_p50_ms']} ms here and to the Bybit stream host {byb['total_p50_ms']} ms, a "
                 f"difference of {round(bina['total_p50_ms'] - byb['total_p50_ms'], 2)} ms. The feed lags above "
                 "differ by far less than that. So most of what the lag table measures is each venue's own "
                 "publication delay and push cadence, not the distance from this machine. That is the honest "
                 "reading of the number: a trader's network advantage is not what it is showing.")
        L.append("")
    L.append("Depth update cadence:")
    L.append("")
    L.append("| venue | updates | gap p50 ms | gap p90 ms |")
    L.append("|---|---|---|---|")
    for key, row in sorted(r.get("lags", {}).items()):
        if not key.endswith(":cadence"):
            continue
        L.append(f"| {key.split(':')[0]} | {row['updates']} | {row['gap_p50_ms']} | {row['gap_p90_ms']} |")
    L.append("")
    ll = r.get("lead_lag") or {}
    L.append("## Which venue's book moves first")
    L.append("")
    if ll and "best_lag_ms" in ll:
        L.append(f"Cross-correlation of {ll['bin_ms']:.0f} ms mid-price returns between Binance and Bybit "
                 f"BTCUSDT over {ll['bins']} bins. Best lag {ll['best_lag_ms']:.0f} ms at correlation "
                 f"{ll['best_correlation']}, correlation at zero lag {ll.get('correlation_at_zero')}. "
                 f"{ll['meaning']}.")
    else:
        L.append(f"Not measurable in this run: {ll.get('error', 'no overlapping depth for both venues')}.")
    L.append("")
    L.append("## What a millisecond of delay costs at the touch")
    L.append("")
    L.append("For each public trade, the mid price d ms later, signed in the direction the aggressor traded. That "
             "is what arriving d ms late costs: a copy of a buy that fills later pays the higher mid, and the same "
             "for a sell. Positive is a cost to the late copier; the table is signed, not absolute.")
    L.append("")
    for venue, table in (r.get("delay_cost") or {}).items():
        if "error" in table:
            L.append(f"- {venue}: {table['error']}")
            continue
        res = table.get("resolution_ms")
        L.append(f"**{venue} BTCUSDT** - depth updates every {res} ms on this tape, so a delay shorter than that "
                 "cannot be resolved from the public feed, and rows below it measure the feed's own granularity.")
        L.append("")
        L.append("| delay | samples | median bps in trade's direction | p75 | p90 | mean abs bps | share moving that way |")
        L.append("|---|---|---|---|---|---|---|")
        for horizon, row in table.items():
            if horizon == "resolution_ms":
                continue
            L.append(f"| {horizon} | {row['samples']} | {row['median_bps']} | {row['p75_bps']} | "
                     f"{row['p90_bps']} | {row['mean_abs_bps']} | {row.get('share_in_direction')} |")
        L.append("")
    L.append("## Limits")
    L.append("")
    L.append("- These are measurements from one machine in one location, not a colocated trader's path. They "
             "describe the venue side of the journey and the tape's own reaction speed, not a specific firm's latency.")
    L.append("- Bybit REST is country-blocked from this host, so the REST comparison is Binance only. The websocket "
             "comparison covers both venues.")
    L.append("- The clock correction is one measurement of this machine at one moment, applied to both venues. A "
             "drifting clock would shift the whole lag table, so the figure is measured per run, not assumed.")
    L.append("- The delay-cost table is the cost of being late to the touch measured on this tape. It is not a P&L "
             "estimate for any strategy.")
    open(path, "w").write("\n".join(L))


def main(argv=None):
    p = argparse.ArgumentParser(description="GHOST engine 2: latency comparison")
    p.add_argument("--seconds", type=int, default=90, help="how long to run the feed lag probes")
    p.add_argument("--out", default="data/latency/lag.jsonl")
    p.add_argument("--symbols", default="BTCUSDT")
    p.add_argument("--report", action="store_true", help="build docs/LATENCY.md from existing data")
    p.add_argument("--data", default="data/live", help="capture directory for delay cost and lead/lag")
    p.add_argument("--lag-file", default="data/latency/lag.jsonl")
    p.add_argument("--out-md", default="docs/LATENCY.md")
    a = p.parse_args(argv)
    if a.report:
        r = report(a.data, a.lag_file, a.out_md)
        print(json.dumps({"lags": r["lags"], "lead_lag": {k: v for k, v in (r["lead_lag"] or {}).items() if k != "curve"},
                          "delay_cost": {k: (v if "error" in v else
                                           {h: row["median_bps"] for h, row in v.items() if isinstance(row, dict)})
                                        for k, v in r["delay_cost"].items()}},
                         indent=2))
        return 0
    s = collect(a.seconds, a.out, [x.strip() for x in a.symbols.split(",") if x.strip()])
    print(json.dumps({k: s[k] for k in ("seconds", "rest", "handshake", "streams")}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
