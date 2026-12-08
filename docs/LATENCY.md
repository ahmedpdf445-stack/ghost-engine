# Engine 2 - latency comparison across venues

Generated 2026-12-08T12:27:27.292847+00:00 from live public endpoints. Every number below was measured on this machine; nothing is estimated from documentation or assumed.

## REST round trip (public time endpoint)

| venue | endpoint | samples | p50 ms | p90 ms | min ms | clock offset ms | offset spread ms |
|---|---|---|---|---|---|---|---|
| binance | `data-api.binance.vision` | 10 | 382.16 | 396.8 | 377.4 | 171.18 | 7.13 |
| bybit | `api.bybit.com` | 0 | unmeasurable | - | - | - | - |

Bybit REST failed 10 of its samples from this host (HTTPError: HTTP Error 403: Forbidden). Its REST round trip is therefore not measurable here and is reported as unmeasurable, not as a number.

## TCP connect and TLS handshake to the websocket host

| venue | host | samples | TCP connect p50 ms | TLS handshake p50 ms | total p50 ms |
|---|---|---|---|---|---|
| binance | `data-stream.binance.vision:443` | 8 | 96.73 | 194.57 | 291.82 |
| bybit | `stream.bybit.com:443` | 8 | 2.09 | 4.23 | 6.43 |

## This machine's clock, measured

SNTP against 4 independent time servers, keeping the lowest round trip per server, puts this machine's clock 28.12 ms low (positive means the server clock is ahead). Across servers the estimates span 2.15 ms. Every lag below has that error removed.

| server | samples | round trip ms | offset ms |
|---|---|---|---|
| `time.google.com` | 4 | 7.07 | 28.92 |
| `time.cloudflare.com` | 4 | 5.5 | 27.33 |
| `pool.ntp.org` | 4 | 18.23 | 29.38 |
| `time.windows.com` | 4 | 43.52 | 27.23 |

For contrast, the same clock measured against the venue REST time endpoint gives binance 171.18 ms. That endpoint answers in about 380 ms here, so its midpoint estimate carries the path's asymmetry and is not used for the correction. It is printed so the two can be compared.

## Feed lag: exchange event time to local receipt

| venue | stream | samples | p50 ms | p90 ms | p99 ms | min ms | clock offset removed ms | offset source |
|---|---|---|---|---|---|---|---|---|
| binance | depth | 433 | 47.47 | 48.19 | 51.75 | 28.69 | 28.12 | SNTP host clock, applied to both venues |
| binance | trade | 550 | 48.44 | 49.65 | 51.4 | 47.62 | 28.12 | SNTP host clock, applied to both venues |
| bybit | depth | 1670 | 44.48 | 45.01 | 46.0 | 43.66 | 28.12 | SNTP host clock, applied to both venues |
| bybit | trade | 608 | 47.06 | 47.78 | 47.96 | 45.3 | 28.12 | SNTP host clock, applied to both venues |

The two venues' paths are not alike: TCP plus TLS to the Binance stream host took 291.82 ms here and to the Bybit stream host 6.43 ms, a difference of 285.39 ms. The feed lags above differ by far less than that. So most of what the lag table measures is each venue's own publication delay and push cadence, not the distance from this machine. That is the honest reading of the number: a trader's network advantage is not what it is showing.

Depth update cadence:

| venue | updates | gap p50 ms | gap p90 ms |
|---|---|---|---|
| binance | 431 | 100.0 | 100.0 |
| bybit | 1669 | 20.0 | 40.0 |

## Which venue's book moves first

Cross-correlation of 100 ms mid-price returns between Binance and Bybit BTCUSDT over 5444 bins. Best lag 0 ms at correlation 0.4533, correlation at zero lag 0.4533. Positive lag means the second venue follows the first by that many ms.

## What a millisecond of delay costs at the touch

For each public trade, the mid price d ms later, signed in the direction the aggressor traded. That is what arriving d ms late costs: a copy of a buy that fills later pays the higher mid, and the same for a sell. Positive is a cost to the late copier; the table is signed, not absolute.

**binance BTCUSDT** - depth updates every 100.0 ms on this tape, so a delay shorter than that cannot be resolved from the public feed, and rows below it measure the feed's own granularity.

| delay | samples | median bps in trade's direction | p75 | p90 | mean abs bps | share moving that way |
|---|---|---|---|---|---|---|
| 10ms | 25065 | 0.0 | 0.0 | 0.0 | 0.1568 | 0.077 |
| 25ms | 25065 | 0.0 | 0.0 | 1.4998 | 0.397 | 0.187 |
| 50ms | 25065 | 0.0 | 1.3 | 2.4367 | 0.9068 | 0.411 |
| 100ms | 25065 | 1.1538 | 2.1338 | 3.4988 | 1.7751 | 0.798 |
| 250ms | 25065 | 1.2674 | 2.4086 | 4.2902 | 2.096 | 0.79 |
| 500ms | 25063 | 1.2471 | 2.6979 | 4.821 | 2.3018 | 0.746 |
| 1000ms | 25057 | 1.3735 | 3.3083 | 5.7011 | 2.7755 | 0.717 |

**bybit BTCUSDT** - depth updates every 20.0 ms on this tape, so a delay shorter than that cannot be resolved from the public feed, and rows below it measure the feed's own granularity.

| delay | samples | median bps in trade's direction | p75 | p90 | mean abs bps | share moving that way |
|---|---|---|---|---|---|---|
| 10ms | 14253 | 0.0 | 0.5221 | 1.7596 | 0.6464 | 0.33 |
| 25ms | 14253 | 1.0401 | 2.0968 | 4.8416 | 2.0517 | 0.802 |
| 50ms | 14253 | 1.103 | 2.1409 | 5.7021 | 2.1786 | 0.791 |
| 100ms | 14253 | 1.1621 | 2.3577 | 6.3708 | 2.3131 | 0.792 |
| 250ms | 14234 | 1.2803 | 2.8545 | 6.0285 | 2.5667 | 0.768 |
| 500ms | 14229 | 1.326 | 3.232 | 6.0506 | 2.7555 | 0.726 |
| 1000ms | 14229 | 1.3979 | 3.8249 | 7.4883 | 3.4182 | 0.689 |

## Limits

- These are measurements from one machine in one location, not a colocated trader's path. They describe the venue side of the journey and the tape's own reaction speed, not a specific firm's latency.
- Bybit REST is country-blocked from this host, so the REST comparison is Binance only. The websocket comparison covers both venues.
- The clock correction is one measurement of this machine at one moment, applied to both venues. A drifting clock would shift the whole lag table, so the figure is measured per run, not assumed.
- The delay-cost table is the cost of being late to the touch measured on this tape. It is not a P&L estimate for any strategy.