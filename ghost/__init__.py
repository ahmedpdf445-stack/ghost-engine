"""GHOST - parent-order reconstruction and follower detection on public market data.

Everything here reads free public exchange endpoints: no account, no API key,
no order placement. Public tape carries no participant identifiers on Binance
or Bybit, so every "participant" GHOST reports is a cluster of observable
executions, never an identified firm. That limit is stated in every result.
"""
__version__ = "0.1.0"
