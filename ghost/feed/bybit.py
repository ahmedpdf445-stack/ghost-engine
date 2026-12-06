"""Bybit v5 spot public market data.

api.bybit.com REST is blocked from this host's jurisdiction (CloudFront
returns a country block), but stream.bybit.com websockets are reachable and
carry the same public order book and trade tape. Bybit's websocket delivers a
full snapshot followed by level deltas, so no REST snapshot is needed.

Depth: orderbook.50.BTCUSDT (50 levels each side, push on change).
Tape:  publicTrade.BTCUSDT.
"""
from __future__ import annotations

import json
import time
from typing import Iterator

import websocket

from ..model import DepthEvent, Trade
from .base import FeedError, VenueFeed, log, now_ms

WS_URL = "wss://stream.bybit.com/v5/public/spot"


class _BybitBase(VenueFeed):
    venue = "bybit"

    def _connect(self, topic: str):
        ws = websocket.create_connection(WS_URL, timeout=20)
        ws.send(json.dumps({"op": "subscribe", "args": [topic]}))
        log.info("bybit %s connected %s", topic, self.symbol)
        return ws

    @staticmethod
    def _frames(ws) -> Iterator[dict]:
        while True:
            raw = ws.recv()
            if not raw:
                raise FeedError("empty frame")
            msg = json.loads(raw)
            if msg.get("op") == "ping":
                ws.send(json.dumps({"op": "pong"}))
                continue
            if msg.get("success") is False:
                raise FeedError(f"bybit error: {msg.get('ret_msg')}")
            yield msg


class BybitDepthFeed(_BybitBase):
    kind = "depth"

    def __init__(self, symbol: str = "BTCUSDT", depth: int = 50):
        super().__init__(symbol)
        self.depth = depth
        self.snapshots = 0

    def _session(self) -> Iterator[DepthEvent]:
        ws = self._connect(f"orderbook.{self.depth}.{self.symbol}")
        try:
            for msg in self._frames(ws):
                topic = msg.get("topic", "")
                if not topic.startswith("orderbook."):
                    continue
                data = msg["data"]
                kind = msg.get("type", "delta")
                if kind == "snapshot":
                    self.snapshots += 1
                yield DepthEvent(
                    venue=self.venue,
                    symbol=self.symbol,
                    kind="snapshot" if kind == "snapshot" else "delta",
                    ts_exchange_ms=int(msg.get("ts") or now_ms()),
                    ts_local_ms=now_ms(),
                    seq=int(data.get("u") or msg.get("ts") or 0),
                    bids=[(float(p), float(q)) for p, q in data.get("b", [])],
                    asks=[(float(p), float(q)) for p, q in data.get("a", [])],
                )
        finally:
            try:
                ws.close()
            except Exception:  # noqa: BLE001
                pass


class BybitTradeFeed(_BybitBase):
    kind = "trade"

    def __init__(self, symbol: str = "BTCUSDT"):
        super().__init__(symbol)

    def _session(self) -> Iterator[Trade]:
        ws = self._connect(f"publicTrade.{self.symbol}")
        try:
            for msg in self._frames(ws):
                if not msg.get("topic", "").startswith("publicTrade."):
                    continue
                for t in msg.get("data", []):
                    yield Trade(
                        venue=self.venue,
                        symbol=self.symbol,
                        ts_exchange_ms=int(t["T"]),
                        ts_local_ms=now_ms(),
                        price=float(t["p"]),
                        size=float(t["v"]),
                        side="buy" if t["S"] == "Buy" else "sell",
                        trade_id=str(t.get("i", "")),
                    )
        finally:
            try:
                ws.close()
            except Exception:  # noqa: BLE001
                pass
