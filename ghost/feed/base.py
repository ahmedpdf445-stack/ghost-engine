"""Shared plumbing: clock helpers, retrying stream loop."""
from __future__ import annotations

import logging
import time
from typing import Iterator

log = logging.getLogger(__name__)


def now_ms() -> float:
    return time.time() * 1000.0


class FeedError(RuntimeError):
    pass


class VenueFeed:
    """Base class: subclasses implement _session() as a generator."""

    venue = "unknown"
    kind = "depth"

    def __init__(self, symbol: str):
        self.symbol = symbol
        self.connects = 0
        self.reconnects = 0
        self.errors = 0
        self.last_error = ""

    def stream(self) -> Iterator:
        while True:
            try:
                self.connects += 1
                yield from self._session()
            except GeneratorExit:
                raise
            except Exception as exc:  # noqa: BLE001 - a feed must survive anything
                self.errors += 1
                self.last_error = f"{type(exc).__name__}: {exc}"
                self.reconnects += 1
                log.warning("%s %s feed error: %s", self.venue, self.kind, self.last_error)
                time.sleep(min(2.0 * self.reconnects, 30.0))

    def _session(self):
        raise NotImplementedError
