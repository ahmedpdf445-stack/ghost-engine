"""Binance spot public market data.

Endpoints are the market-data-only hosts, which need no API key and no
account. api.binance.com answers 451 from this host's jurisdiction, so the
connector uses data-api.binance.vision (REST snapshots) and
data-stream.binance.vision (websocket), which serve the same public data.

Depth is the diff stream (@depth@100ms) synchronised against a REST
snapshot using the documented U/u/lastUpdateId procedure, so the local book
is the venue's book and not a partial view of it.
"""
from __future__ import annotations

import json
import time
import urllib.request
from typing import Iterator, Optional

import websocket

from ..model import DepthEvent, Trade
from .base import FeedError, VenueFeed, log, now_ms

WS_BASE = "wss://data-stream.binance.vision"
REST_DEPTH = "https://data-api.binance.vision/api/v3/depth?symbol={symbol}&limit={limit}"


def fetch_snapshot(symbol: str, limit: int = 1000, retries: int = 5) -> dict:
    url = REST_DEPTH.format(symbol=symbol, limit=limit)
    last: Optional[Exception] = None
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "sentinel-quant/0.1"})
            with urllib.request.urlopen(req, timeout=10) as resp:
                return json.loads(resp.read().decode())
        except Exception as exc:  # noqa: BLE001
            last = exc
            time.sleep(0.5 * (attempt + 1))
    raise FeedError(f"snapshot failed for {symbol}: {last}")


def _levels(raw) -> list:
    return [(float(p), float(q)) for p, q in raw]


class BinanceDepthFeed(VenueFeed):
    venue = "binance"
    kind = "depth"

    def __init__(self, symbol: str = "BTCUSDT", snapshot_limit: int = 1000):
        super().__init__(symbol)
        self.snapshot_limit = snapshot_limit
        self.resyncs = 0
        self.skipped_old = 0

    def _session(self) -> Iterator[DepthEvent]:
        url = f"{WS_BASE}/ws/{self.symbol.lower()}@depth@100ms"
        ws = websocket.create_connection(url, timeout=20)
        log.info("binance depth connected %s", self.symbol)
        try:
            buffered = []
            deadline = time.time() + 1.0
            while time.time() < deadline:
                ws.settimeout(2.0)
                try:
                    buffered.append(json.loads(ws.recv()))
                except Exception:  # noqa: BLE001
                    break
            snap = fetch_snapshot(self.symbol, self.snapshot_limit)
            last_update_id = int(snap["lastUpdateId"])
            yield DepthEvent(
                venue=self.venue,
                symbol=self.symbol,
                kind="snapshot",
                ts_exchange_ms=int(snap.get("lastUpdateId") and now_ms() or now_ms()),
                ts_local_ms=now_ms(),
                seq=last_update_id,
                bids=_levels(snap["bids"]),
                asks=_levels(snap["asks"]),
            )
            pending = buffered
            ws.settimeout(30.0)
            while True:
                if pending:
                    msg, pending = pending[0], pending[1:]
                else:
                    raw = ws.recv()
                    if not raw:
                        raise FeedError("empty frame")
                    msg = json.loads(raw)
                if msg.get("e") != "depthUpdate":
                    continue
                u_first = int(msg["U"])
                u_last = int(msg["u"])
                if u_last <= last_update_id:
                    self.skipped_old += 1
                    continue
                if not (u_first <= last_update_id + 1 <= u_last):
                    self.resyncs += 1
                    raise FeedError(
                        f"depth gap: U={u_first} u={u_last} lastUpdateId={last_update_id}"
                    )
                last_update_id = u_last
                yield DepthEvent(
                    venue=self.venue,
                    symbol=self.symbol,
                    kind="delta",
                    ts_exchange_ms=int(msg.get("E", now_ms())),
                    ts_local_ms=now_ms(),
                    seq=u_last,
                    bids=_levels(msg.get("b", [])),
                    asks=_levels(msg.get("a", [])),
                )
        finally:
            try:
                ws.close()
            except Exception:  # noqa: BLE001
                pass


class BinanceTradeFeed(VenueFeed):
    venue = "binance"
    kind = "trade"

    def __init__(self, symbol: str = "BTCUSDT"):
        super().__init__(symbol)

    def _session(self) -> Iterator[Trade]:
        url = f"{WS_BASE}/ws/{self.symbol.lower()}@aggTrade"
        ws = websocket.create_connection(url, timeout=20)
        log.info("binance trade connected %s", self.symbol)
        try:
            while True:
                raw = ws.recv()
                if not raw:
                    raise FeedError("empty frame")
                msg = json.loads(raw)
                if msg.get("e") != "aggTrade":
                    continue
                yield Trade(
                    venue=self.venue,
                    symbol=self.symbol,
                    ts_exchange_ms=int(msg["T"]),
                    ts_local_ms=now_ms(),
                    price=float(msg["p"]),
                    size=float(msg["q"]),
                    side="sell" if msg["m"] else "buy",
                    trade_id=str(msg["a"]),
                )
        finally:
            try:
                ws.close()
            except Exception:  # noqa: BLE001
                pass
