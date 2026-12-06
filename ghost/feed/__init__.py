from .binance import BinanceDepthFeed, BinanceTradeFeed
from .bybit import BybitDepthFeed, BybitTradeFeed

DEPTH_FEEDS = {"binance": BinanceDepthFeed, "bybit": BybitDepthFeed}
TRADE_FEEDS = {"binance": BinanceTradeFeed, "bybit": BybitTradeFeed}
