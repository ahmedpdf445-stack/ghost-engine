# GHOST - results from a live public-data capture

Generated 2026-12-06T12:21:58.966844+00:00 from the recording in `data/live`.

## What ran

Public market data only, over free endpoints: Binance spot (`data-api.binance.vision` REST snapshots, `data-stream.binance.vision` websocket) and Bybit spot (`stream.bybit.com` websocket). No account, no API key, no order placement, no spend. Depth and trade tape were recorded to JSONL; every number below is computed from those files by `python -m ghost.analyze`.

Capture window: 2026-12-06 11:00:50.331Z to 2026-12-06 11:09:58.045Z UTC.

### Headline

Over 9.1 minutes of live public tape (63,529 prints, 43 reconstructed parent orders), **no cluster reproduced any parent's fills at a stable lag beyond what same-side flow produces by chance** (mean match rate 0.108 against a same-tape baseline of 0.013; every p-value where an echo existed was 0.93 or higher). The test was not blind: at the largest parent's size it caught an injected copier reproducing 70% or more of the children at 8 ms in every trial, and missed a 30% copier. That is the honest result of this window, not a tuned one.

| venue | pair | trades | tape window (min) | tape notional USD | child orders | parents |
|---|---|---|---|---|---|---|
| binance | BTCUSDT | 25139 | 9.1 | 24,403,060 | 6343 | 9 |
| binance | ETHUSDT | 10668 | 9.09 | 10,363,870 | 3251 | 6 |
| binance | SOLUSDT | 3642 | 9.09 | 2,503,814 | 1781 | 0 |
| bybit | BTCUSDT | 14253 | 9.12 | 18,211,398 | 3937 | 15 |
| bybit | ETHUSDT | 6714 | 9.13 | 2,714,092 | 1905 | 6 |
| bybit | SOLUSDT | 3113 | 9.13 | 2,321,838 | 967 | 7 |

Totals: **63,529 public prints**, **18,184 child orders**, **43 reconstructed parent orders**.

## Step 1 - parent orders reassembled from child orders

A child order is a run of same-side prints no more than 2.0 ms apart. A parent order is a run of child orders on one side with no gap over 2000.0 ms, VWAP drift within 10.0 bps and child sizes within 6.0x of each other. A parent needs at least 5 children and 200.0 ms of working time, so a single sweep is not a parent.

Largest reconstructed parents:

| venue | pair | side | children | prints | window (ms) | notional USD | avg child size | child size CV | size cohesion |
|---|---|---|---|---|---|---|---|---|---|
| bybit | SOLUSDT | sell | 5 | 14 | 233 | 96,123 | 319.796200 | 0.869 | 0.2
| bybit | BTCUSDT | buy | 12 | 35 | 343 | 53,701 | 0.098752 | 0.974 | 0.083
| binance | ETHUSDT | sell | 14 | 38 | 988 | 53,186 | 2.677957 | 0.456 | 0.143
| bybit | BTCUSDT | buy | 12 | 62 | 3293 | 51,541 | 0.094730 | 0.738 | 0.083
| bybit | SOLUSDT | sell | 17 | 28 | 703 | 49,757 | 48.704835 | 0.729 | 0.059
| binance | BTCUSDT | sell | 5 | 51 | 302 | 47,695 | 0.210614 | 0.607 | 0.2
| bybit | BTCUSDT | buy | 10 | 54 | 2747 | 46,698 | 0.103032 | 0.686 | 0.1
| bybit | BTCUSDT | sell | 19 | 51 | 2955 | 41,837 | 0.048598 | 0.741 | 0.263
| bybit | SOLUSDT | sell | 7 | 26 | 3719 | 41,645 | 98.909986 | 0.645 | 0.143
| binance | BTCUSDT | sell | 11 | 63 | 2638 | 39,036 | 0.078485 | 0.836 | 0.182

Size cohesion is the share of children within 2% of the median child size: near 1.0 means equal clips, the fingerprint of one machine splitting an order. On this tape most reconstructed parents sit at 0.0-0.3, i.e. they are sequences that *fit* the parent rule but are better explained by several participants trading the same way at the same time. They are candidates, not attributions.

### Worked example: one parent order, child by child

bybit SOLUSDT sell: 5 children, 14 prints, 233 ms, 96,123 USD, VWAP 60.1154. First child 2026-12-06 11:07:12.750Z, last 2026-12-06 11:07:12.983Z.

| # | time (UTC) | +ms from first | size | price |
|---|---|---|---|---|
| 1 | 2026-12-06 11:07:12.750Z | 0.0 | 858.658700 | 60.12 |
| 2 | 2026-12-06 11:07:12.854Z | 104.0 | 311.103800 | 60.11 |
| 3 | 2026-12-06 11:07:12.916Z | 166.0 | 148.985500 | 60.11 |
| 4 | 2026-12-06 11:07:12.943Z | 193.0 | 169.593100 | 60.11 |
| 5 | 2026-12-06 11:07:12.983Z | 233.0 | 110.639900 | 60.11 |

## Step 2 - follower test on those parents

Each child order of a parent is an anchor. A candidate echo is a different child order, same side and pair, starting 0-1000 ms after an anchor, sized within 3.0x of it, priced within 10.0 bps of it. Match rate is the share of anchors with an echo. Significance is measured against 200 shuffled anchor sets drawn from the same tape and side, so the p-value asks whether the parent's own timing carries the echo rather than same-side flow in general. Lag consistency is the share of matched anchors whose delay sits within 2 ms of the median delay.

| pair | side | children | match rate | baseline | p | lag median (ms) | lag IQR (ms) | lag consistency | echo notional USD | share of parent | confidence | verdict |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| SOLUSDT | sell | 5 | 0.200 | 0.041 | 1.0 | 87 | 0.0 | 1.0 | 11,039 | 0.115 | 0.0 | echo not distinguishable from same-side flow |
| BTCUSDT | buy | 12 | 0.167 | 0.063 | 1.0 | 242.0 | 5.0 | 0.0 | 1,278 | 0.024 | 0.0 | echo not distinguishable from same-side flow |
| ETHUSDT | sell | 14 | 0.000 | 0.000 | None | None |  | None | 0 | 0.000 | 0.0 | no echo found |
| BTCUSDT | sell | 5 | 0.200 | 0.000 | 0.93 | 567 | 0.0 | 1.0 | 1,512 | 0.032 | 0.07 | echo not distinguishable from same-side flow |
| ETHUSDT | buy | 5 | 0.000 | 0.000 | None | None |  | None | 0 | 0.000 | 0.0 | no echo found |
| BTCUSDT | buy | 12 | 0.083 | 0.000 | 1.0 | 933 | 0.0 | 1.0 | 9,240 | 0.179 | 0.0 | echo not distinguishable from same-side flow |
| SOLUSDT | sell | 17 | 0.118 | 0.000 | 1.0 | 512.5 | 2.6 | 0.0 | 12,344 | 0.248 | 0.0 | echo not distinguishable from same-side flow |
| BTCUSDT | buy | 10 | 0.100 | 0.000 | 1.0 | 612 | 0.0 | 1.0 | 5,526 | 0.118 | 0.0 | echo not distinguishable from same-side flow |

## What the data showed

- Mean match rate 0.108 against a shuffled-anchor baseline of 0.013.
- Median lag across parents with an echo: 539.8 ms.
- Mean confidence 0.009; mean share of parent notional matched by the echo 0.089.
- Verdicts: {"echo not distinguishable from same-side flow": 6, "no echo found": 2}.

## What this test could have caught

Measured on the real tape by injecting a copier at 8 ms after a share of the children of the largest parent (bybit SOLUSDT sell, 5 children, 96,123 USD). Synthetic bursts exist only inside this measurement; nothing here is a market finding.

| share of children copied | injected per trial | detected | trials | lag found (ms) |
|---|---|---|---|---|
| 100% | 5 | 2 | 2 | 8.0 |
| 70% | 4 | 2 | 2 | 8.0 |
| 50% | 2 | 1 | 2 | 8.0 |
| 30% | 2 | 0 | 2 | None |

On this tape at this parent size the test caught a copier reproducing 70% or more of the children in every trial.

## Limits, stated plainly

- The public tape carries no participant or order ids. GHOST reports a cluster of executions that reproduces a parent's fills at a stable delay. It cannot name the firm behind that cluster, and does not claim to.
- A high match rate means the parent's timing is echoed more than same-side flow in general. Microstructure echoes have ordinary causes: other desks splitting orders, momentum followers, cross-venue arbitrage, makers repricing after a sweep. Separating a copier from that background needs a longer window plus the customer's own execution records or venue identity data.
- One capture window is not a seven-day evidence run. It shows the machinery works on real data and what the tape looks like; it does not establish that any given whale is being copied.
- Binance and Bybit tapes are analysed separately. The same order routed to both venues cannot be joined without order ids.

## Reproduce

```bash
python -m ghost.capture --seconds 600 --out data/live
python -m ghost.analyze --data data/live --top 5
python -m ghost.live --seconds 300
```
