"""Live view: watch GHOST work on the live public tape.

    python -m ghost.live --seconds 600
    # in another shell, for the browser view:
    python3 -m http.server 8000 -d reports     # http://localhost:8000/live.html

The terminal view refreshes once a second. The same state goes to
reports/live_state.json, which reports/live.html polls. Everything shown is
measured from the live feed in this process; nothing is simulated.
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import threading
import time
from datetime import datetime, timezone

from .book import OrderBook
from .feed import DEPTH_FEEDS, TRADE_FEEDS
from .follower import FollowerParams, analyse_parent, describe as describe_follower
from .reconstruct import ReconstructParams, describe_parent, reconstruct_parents, segment_bursts

RESET, DIM, BOLD = "\033[0m", "\033[2m", "\033[1m"
RED, GREEN, YELLOW, CYAN = "\033[31m", "\033[32m", "\033[33m", "\033[36m"


class LiveStream:
    def __init__(self, venue: str, symbol: str):
        self.venue = venue
        self.symbol = symbol
        self.book = OrderBook(venue, symbol)
        self.depth_feed = DEPTH_FEEDS[venue](symbol)
        self.trade_feed = TRADE_FEEDS[venue](symbol)
        self.trades = collections.deque(maxlen=200_000)
        self.stop = threading.Event()
        self.lock = threading.Lock()
        self.trade_count = 0
        self.depth_count = 0
        self.errors: list[str] = []

    def _depth(self):
        try:
            for ev in self.depth_feed.stream():
                if self.stop.is_set():
                    break
                with self.lock:
                    self.book.apply(ev)
                    self.depth_count += 1
        except Exception as exc:  # noqa: BLE001
            self.errors.append(f"depth {type(exc).__name__}: {exc}")

    def _trades(self):
        try:
            for tr in self.trade_feed.stream():
                if self.stop.is_set():
                    break
                with self.lock:
                    self.trades.append(tr)
                    self.trade_count += 1
        except Exception as exc:  # noqa: BLE001
            self.errors.append(f"trade {type(exc).__name__}: {exc}")

    def start(self):
        for fn in (self._depth, self._trades):
            threading.Thread(target=fn, daemon=True).start()

    def snapshot(self, window_s: float) -> dict:
        cutoff = time.time() * 1000.0 - window_s * 1000.0
        with self.lock:
            recent = [t for t in self.trades if t.ts_exchange_ms >= cutoff]
            bb, ba = self.book.best_bid(), self.book.best_ask()
            return {
                "recent": recent,
                "best_bid": bb[0] if bb else None,
                "best_ask": ba[0] if ba else None,
                "mid": self.book.mid(),
                "spread_bps": self.book.spread_bps(),
                "imbalance": self.book.imbalance(10.0),
                "depth_events": self.depth_count,
                "trades_total": self.trade_count,
            }


def build_state(streams, rp: ReconstructParams, fp: FollowerParams, window_s: float, started: float) -> dict:
    state = {"ts_utc": datetime.now(timezone.utc).isoformat(), "window_s": window_s,
             "uptime_s": round(time.time() - started, 1), "streams": [], "parents": [], "echo": None}
    best = None
    for s in streams:
        snap = s.snapshot(window_s)
        trades = sorted(snap["recent"], key=lambda t: (t.ts_exchange_ms, t.ts_local_ms))
        bursts = segment_bursts(trades, rp.burst_gap_ms) if len(trades) >= 20 else []
        parents = reconstruct_parents(bursts, rp) if bursts else []
        state["streams"].append({
            "venue": s.venue, "symbol": s.symbol,
            "mid": snap["mid"], "best_bid": snap["best_bid"], "best_ask": snap["best_ask"],
            "spread_bps": None if snap["spread_bps"] is None else round(snap["spread_bps"], 3),
            "imbalance_10bps": None if snap["imbalance"] is None else round(snap["imbalance"], 3),
            "trades_in_window": len(trades),
            "trades_total": snap["trades_total"],
            "depth_events_total": snap["depth_events"],
            "bursts_in_window": len(bursts),
            "parents_in_window": len(parents),
            "trades_per_s": round(len(trades) / window_s, 1),
            "error": s.errors[-1] if s.errors else "",
        })
        for p in parents[-8:]:
            d = describe_parent(p)
            d["age_s"] = round((time.time() * 1000.0 - p.end_ms) / 1000.0, 1)
            state["parents"].append(d)
            if best is None or p.notional > best[0].notional:
                best = (p, bursts)
    state["parents"].sort(key=lambda d: -d["notional_usd"])
    state["parents"] = state["parents"][:12]
    if best:
        state["echo"] = describe_follower(analyse_parent(best[0], best[1], fp))
    return state


def render(state: dict) -> str:
    out = []
    out.append(f"{BOLD}GHOST LIVE{RESET} {DIM}{state['ts_utc']}  rolling window {state['window_s']}s  "
               f"uptime {state['uptime_s']}s{RESET}")
    out.append("")
    out.append(f"{BOLD}{'venue':7s} {'pair':8s} {'mid':>10s} {'sprd bps':>9s} {'imb10':>7s} "
               f"{'trd/s':>6s} {'prints':>8s} {'child':>6s} {'parents':>8s}{RESET}")
    for r in state["streams"]:
        mid = f"{r['mid']:.2f}" if r["mid"] else "-"
        sprd = "-" if r["spread_bps"] is None else f"{r['spread_bps']:.2f}"
        imb = "-" if r["imbalance_10bps"] is None else f"{r['imbalance_10bps']:+.3f}"
        out.append(f"{r['venue']:7s} {r['symbol']:8s} {mid:>10s} {sprd:>9s} {imb:>7s} "
                   f"{r['trades_per_s']:>6.1f} {r['trades_in_window']:>8d} "
                   f"{r['bursts_in_window']:>6d} {r['parents_in_window']:>8d}")
    out.append("")
    out.append(f"{BOLD}reconstructed parent orders (largest in window){RESET}")
    if not state["parents"]:
        out.append(f"{DIM}  none yet - a parent needs >=5 same-side children inside the merge window{RESET}")
    else:
        out.append(f"{DIM}{'pair':8s} {'side':5s} {'child':>5s} {'window ms':>10s} {'notional USD':>13s} {'age s':>6s}{RESET}")
        for p in state["parents"][:8]:
            out.append(f"{p['symbol']:8s} {p['side']:5s} {p['children']:>5d} {p['window_ms']:>10.0f} "
                       f"{p['notional_usd']:>13,.0f} {p['age_s']:>6.1f}")
    out.append("")
    e = state.get("echo")
    out.append(f"{BOLD}echo test on the largest parent{RESET}")
    if not e:
        out.append(f"{DIM}  waiting for a parent order{RESET}")
    else:
        colour = GREEN if e["verdict"] == "reproducing cluster found" else YELLOW
        out.append(f"  {e['symbol']} {e['side']}  children={e['parent_children']}  "
                   f"match={e['match_rate']:.2f} (baseline {e['baseline_match_rate']:.2f})  "
                   f"p={e['p_value']}  lag={e['lag_median_ms']} ms  "
                   f"consistency={e['lag_consistency']}  confidence={e['confidence']}")
        out.append(f"  {colour}{e['verdict']}{RESET}  {DIM}share of parent taken by echo: {e['take_ratio']:.2f}{RESET}")
    return "\n".join(out)


HTML = """<!doctype html><meta charset="utf-8"><title>GHOST live</title>
<style>
 body{background:#0b0d10;color:#d7dbe0;font:13px/1.45 ui-monospace,SFMono-Regular,Menlo,monospace;margin:24px}
 h1{font-size:15px;letter-spacing:.12em;color:#8ab4f8;font-weight:600;margin:0 0 4px}
 .sub{color:#6b7280;margin-bottom:18px}
 table{border-collapse:collapse;margin:6px 0 20px;width:100%;max-width:1000px}
 th,td{text-align:right;padding:4px 10px;border-bottom:1px solid #1b1f24}
 th{color:#8b949e;font-weight:500}
 td:first-child,th:first-child{text-align:left}
 .buy{color:#3fb950}.sell{color:#f85149}.ok{color:#3fb950}.warn{color:#d29922}
 h2{font-size:12px;letter-spacing:.1em;color:#8b949e;margin:20px 0 2px;font-weight:600;text-transform:uppercase}
</style>
<h1>GHOST</h1><div class="sub" id="sub">connecting...</div>
<h2>Feeds</h2><table id="feeds"></table>
<h2>Reconstructed parent orders</h2><table id="parents"></table>
<h2>Echo test</h2><table id="echo"></table>
<script>
async function tick(){
  try{
    const s = await (await fetch('live_state.json?t='+Date.now())).json();
    document.getElementById('sub').textContent =
      s.ts_utc + '  |  rolling window ' + s.window_s + 's  |  uptime ' + s.uptime_s + 's';
    let f = '<tr><th>venue</th><th>pair</th><th>mid</th><th>spread bps</th><th>imb 10bps</th><th>trades/s</th><th>prints</th><th>child orders</th><th>parents</th></tr>';
    for(const r of s.streams){
      f += '<tr><td>'+r.venue+'</td><td>'+r.symbol+'</td><td>'+(r.mid?r.mid.toFixed(2):'-')+'</td><td>'+
        (r.spread_bps===null?'-':r.spread_bps)+'</td><td>'+(r.imbalance_10bps===null?'-':r.imbalance_10bps)+'</td><td>'+
        r.trades_per_s+'</td><td>'+r.trades_in_window+'</td><td>'+r.bursts_in_window+'</td><td>'+r.parents_in_window+'</td></tr>';
    }
    document.getElementById('feeds').innerHTML = f;
    let p = '<tr><th>pair</th><th>side</th><th>children</th><th>window ms</th><th>notional USD</th><th>age s</th></tr>';
    if(!s.parents.length){ p += '<tr><td colspan="6" style="color:#6b7280">none in window yet</td></tr>'; }
    for(const x of s.parents){
      p += '<tr><td>'+x.symbol+'</td><td class="'+x.side+'">'+x.side+'</td><td>'+x.children+'</td><td>'+
        x.window_ms+'</td><td>'+x.notional_usd.toLocaleString()+'</td><td>'+x.age_s+'</td></tr>';
    }
    document.getElementById('parents').innerHTML = p;
    let e = '';
    if(s.echo){
      const x = s.echo, cls = x.verdict==='reproducing cluster found' ? 'ok' : 'warn';
      e = '<tr><th>pair</th><th>match rate</th><th>baseline</th><th>p</th><th>lag ms</th><th>consistency</th><th>confidence</th><th>share taken</th><th>verdict</th></tr>'+
      '<tr><td>'+x.symbol+' '+x.side+'</td><td>'+x.match_rate+'</td><td>'+x.baseline_match_rate+'</td><td>'+x.p_value+'</td><td>'+
      (x.lag_median_ms===null?'-':x.lag_median_ms)+'</td><td>'+(x.lag_consistency===null?'-':x.lag_consistency)+'</td><td>'+
      x.confidence+'</td><td>'+x.take_ratio+'</td><td class="'+cls+'">'+x.verdict+'</td></tr>';
    } else { e = '<tr><td style="color:#6b7280">waiting for a parent order</td></tr>'; }
    document.getElementById('echo').innerHTML = e;
  }catch(err){ document.getElementById('sub').textContent = 'no live_state.json yet - start python -m ghost.live'; }
}
tick(); setInterval(tick, 1000);
</script>
"""


def write_views(state: dict, out_dir: str = "reports") -> None:
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, "live_state.json"), "w", encoding="utf-8") as fh:
        json.dump(state, fh, indent=2)
    html_path = os.path.join(out_dir, "live.html")
    if not os.path.exists(html_path):
        with open(html_path, "w", encoding="utf-8") as fh:
            fh.write(HTML)


def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument("--symbols", default="BTCUSDT,ETHUSDT,SOLUSDT")
    p.add_argument("--venues", default="binance,bybit")
    p.add_argument("--seconds", type=int, default=300)
    p.add_argument("--window", type=float, default=120.0, help="rolling window in seconds")
    p.add_argument("--refresh", type=float, default=1.0)
    p.add_argument("--no-tty", action="store_true")
    a = p.parse_args(argv)
    rp, fp = ReconstructParams(), FollowerParams()
    streams = [LiveStream(v, s) for v in a.venues.split(",") for s in a.symbols.split(",")]
    for s in streams:
        s.start()
    started = time.time()
    try:
        while time.time() - started < a.seconds:
            state = build_state(streams, rp, fp, a.window, started)
            write_views(state)
            if not a.no_tty:
                print("\033[2J\033[H" + render(state), flush=True)
            else:
                print(json.dumps({"t": state["ts_utc"], "parents": len(state["parents"]),
                                  "echo": state["echo"]["verdict"] if state["echo"] else None}), flush=True)
            time.sleep(a.refresh)
    except KeyboardInterrupt:
        pass
    finally:
        for s in streams:
            s.stop.set()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
