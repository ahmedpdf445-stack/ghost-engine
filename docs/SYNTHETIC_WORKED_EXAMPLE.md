# GHOST CUSTOMER REPORT - SYNTHETIC DEMO - worked example (planted 8 ms copier)

> **SYNTHETIC DATA.** This report was produced from a generated dataset with a planted copier. It demonstrates the output format only. Nothing in it is a market finding, and no part of it should be quoted as evidence about any real participant.

## What was ingested

- file: `data/synthetic/SYNTHETIC_customer_fills.csv` (csv)
- rows: 220 read, 220 valid, 0 errors
- executions: 220 distinct order ids, 3 declared parent orders (100% of executions carry a parent id)
- window: 2026-12-06T23:33:20+00:00 to 2026-12-06T23:34:19.473076+00:00 (59.5 s)
- venues: binance; pairs: BTCUSDT
- timestamp resolution: finest gap 0.65 ms, median print gap 232.319 ms

## Parents found

| parent | venue | pair | side | children | prints | window ms | notional USD | size cohesion |
|---|---|---|---|---|---|---|---|---|
| P-A | binance | BTCUSDT | buy | 60 | 60 | 17700.0 | 1,354,189 | 0.917 |
| P-C | binance | BTCUSDT | buy | 120 | 120 | 59364.6 | 409,591 | 0.05 |
| P-B | binance | BTCUSDT | sell | 40 | 40 | 17550.0 | 450,076 | 1.0 |

## Follower test

Lag spectrum 0-1000 ms in 1 ms bins; match rate at the peak lag; 200 shuffled-anchor nulls drawn from the same pool and side, with the p-value taken against the best lag anywhere in each shuffle. Lag consistency is the share of matched children within 2 ms of the median delay.

| parent | channel | pair | side | children | candidates seen | match rate | baseline | p | lag median ms | lag IQR ms | consistency | confidence | verdict |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| P-A | own_fills | BTCUSDT | buy | 60 | 0 | 0.000 | 0.000 | None | None | None | None | 0.0 | no echo found |
| P-A | market_tape | BTCUSDT | buy | 60 | 45 | 0.750 | 0.044 | 0.0 | 8.0 | 0.0 | 1.0 | 1.0 | reproducing cluster found |
| P-C | own_fills | BTCUSDT | buy | 120 | 0 | 0.000 | 0.000 | None | None | None | None | 0.0 | no echo found |
| P-C | market_tape | BTCUSDT | buy | 120 | 285 | 0.050 | 0.150 | 0.97 | 457.1 | 3.4 | 0.667 | 0.025 | echo not distinguishable from same-side flow |
| P-B | own_fills | BTCUSDT | sell | 40 | 6 | 0.050 | 0.000 | 1.0 | 653.5 | 0.3 | 1.0 | 0.0 | echo not distinguishable from same-side flow |
| P-B | market_tape | BTCUSDT | sell | 40 | 1 | 0.025 | 0.006 | 0.8 | 367.0 | 0.0 | 1.0 | 0.2 | echo not distinguishable from same-side flow |

### Lag distribution (matched echoes, all tests)

| lag band (ms) | echoes |
|---|---|
| 0-5 | 0 |
| 5-10 | 45 |
| 10-25 | 0 |
| 25-50 | 0 |
| 50-100 | 0 |
| 100-250 | 0 |
| 250-500 | 7 |
| 500-1000 | 2 |
| total | 54 |

## Verdict

**FOUND.** 1 of 6 tests show a cluster reproducing the parent's fills at a stable delay beyond the same-pool baseline.

- P-A / market_tape: match rate 0.75, lag 8.0 ms, p=0.0, consistency 1.0, share of parent taken 0.60

- parents found: 3
- tests run: 6 (own fills and market tape for each parent)
- candidate echoes considered: 337
- tests rejected as chance: 5

## False-positive control

Every p-value above comes from re-running the whole procedure on shuffled anchor sets drawn from the same pool, with the null taking the best lag anywhere in each shuffle. That is what stops 1000 lag bins from manufacturing a hit. A test showing a match rate above baseline but a p-value near 1.0 is the case this control exists to reject, and those cases appear above as rejected.

## Limits

- A parent order here is the customer's own grouping: declared parent ids where the venue or broker supplied them, reconstruction where they did not. The report says which was used.

- On the market-tape channel the copier is an anonymous cluster of public executions, not a named firm. On the own-fills channel it is another of the customer's own orders, which is how a rogue desk or a duplicated strategy shows up.

- NOT FOUND means this window does not evidence copying; it does not prove absence. The power of the test depends on how many children a parent has and how dense the pool is.

## Reproduce

```bash
python3 -m ghost.customer --fills data/synthetic/SYNTHETIC_customer_fills.csv --tape data/synthetic/SYNTHETIC_tape_trades.jsonl --label 'worked example (planted 8 ms copier)' --synthetic
```