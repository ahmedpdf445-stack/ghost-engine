# GHOST

Finds the participant copying a large order, using free public exchange data and a customer's own fills.

A large order is never one order. It is a hundred small child orders, and the desk placing them assumes the market sees a hundred independent traders. GHOST does the opposite: it puts the children back together into one parent order, then tests whether some other cluster of executions reproduces that parent's fills at a stable delay.

## The three engines, one line each

| Engine | What it does | Status |
|---|---|---|
| 1. Alpha-copy detection | Reassembles child orders into parent orders, then tests whether another cluster of executions reproduces that parent's fills at a stable delay. A behavioural fingerprint, not a formula. | built, runs on live public tape and on customer fills |
| 2. Latency comparison across venues | Measures REST round trip, TCP and TLS handshake, feed lag against a measured clock, push cadence, cross-venue lead/lag and what a millisecond of delay costs at the touch. | built, measured on live Binance and Bybit endpoints |
| 3. Manipulation and spoofing detection | Finds fleeting large quotes, layering episodes, imbalance reversals and sweep-and-reverse on the order book, then tests whether the book actually moved where the quote pointed. | built, measured on the Dec 6 capture |
| 3b. Neutralise the copier within 60 seconds | Deliberately not built. It needs order placement on a funded account, which this project does not do: no account, no key, no order, no spend. | not built, and not going to be |

## Headline numbers, and the window each one came from

Every figure below is measured on public exchange data. Each is a sample of one window, not a standing property of a venue.

**One 9.1 minute capture, Dec 6, Binance and Bybit spot, BTC/ETH/SOL, 63,529 prints, zero feed errors.**

- Alpha-copy: 43 reconstructed parent orders, no copier. Match rates 0.00 to 0.20 against same-tape baselines of 0.00 to 0.06, p-values 0.93 to 1.00. The test was not blind: a copier injected at 8 ms was caught reproducing 100% and 70% of a parent's children, and a 30% copier was missed.
- Manipulation, BTCUSDT: 709 large quotes on Binance and 590 on Bybit, of which 86% and 91% were fleeting and untraded. 15 and 61 layering episodes. 92.1 million and 35.6 million dollars of quote notional flagged.
- The honest half of that: only 34.1% (Binance) and 18.9% (Bybit) of those flagged quotes had the book move toward them, and 13.4% and 11.0% moved by 1 basis point or more. Most of these are fleeting quote patterns, not demonstrated manipulation. The count and the base rate ship together.

**One latency run, Dec 8, from one machine in one location, both venues, live endpoints.**

- REST round trip to the Binance public time endpoint: 382 ms p50. Bybit's REST endpoint returned HTTP 403 ten times out of ten from this host, so its REST round trip is reported as unmeasurable rather than guessed.
- TCP plus TLS to the websocket host: 291.8 ms to Binance, 6.4 ms to Bybit.
- Feed lag, exchange event time to local receipt, after removing this machine's clock error (28.12 ms low, measured over SNTP against four servers): 47.5 ms Binance depth, 48.4 ms Binance trades, 44.5 ms Bybit depth, 47.1 ms Bybit trades.
- Push cadence: Binance every 100 ms, Bybit every 20 ms. Cross-venue lead/lag at 100 ms bins: best lag 0 ms, correlation 0.45.
- Cost of arriving late, BTCUSDT, median basis points in the trade's direction: 1.15 at 100 ms and 1.37 at 1000 ms on Binance, 1.16 and 1.40 on Bybit. Below a venue's own cadence the figure is zero by construction, and the report says so instead of printing a false sub-100 ms number.
- How to read it: the two paths differ by 285 ms on handshake and about 3 ms on feed lag. That lag is each venue's own publication delay and push cadence, not network distance. Nothing here implies a colocation edge.

Full numbers: [docs/RESULTS.md](docs/RESULTS.md), [docs/MANIPULATION.md](docs/MANIPULATION.md), [docs/LATENCY.md](docs/LATENCY.md).

## Three bugs caught while building this, and fixed

Kept in the record because a reader should be able to see the numbers being checked rather than trusted.

1. The clock correction in the latency engine had its sign inverted, which printed feed lags of -150 ms. Caught by measuring the same clock a second way, over SNTP, and comparing.
2. The delay-cost table binned the mid price at 100 ms before measuring it, so every horizon under 100 ms came out at exactly 0.0 basis points for both venues. Now measured on raw depth events, with each venue's cadence printed as the resolution floor.
3. The manipulation report text still described older thresholds (5x the median level, 10 bps band) while the code used the tape-derived ones (top 0.5% of level notionals, 10x, 20 bps). Regenerated from the code.


```mermaid
flowchart LR
  T["Binance + Bybit public tape<br/>depth and trades, no key"] --> C["capture<br/>JSONL + manifest"]
  C --> CH["child orders<br/>same-side prints ≤2 ms apart"]
  CH --> P["parent orders<br/>≤2 s gaps · child size ≤6× · ≥5 children"]
  F["customer fills<br/>CSV / JSON"] --> P
  P --> L["follower test<br/>lag spectrum, 1 ms bins"]
  L --> N["null model<br/>200 shuffled anchor sets"]
  N --> V["verdict + confidence<br/>match rate · p-value · lag consistency"]
```

## What it found on real data

![Detection sensitivity: injected copier at an 8 ms lag](https://raw.githubusercontent.com/ahmedpdf445-stack/ahmedpdf445-stack/main/assets/detection-sensitivity.png)

![Sensitivity animation](https://raw.githubusercontent.com/ahmedpdf445-stack/ahmedpdf445-stack/main/assets/ghost-sensitivity.gif)

A 9.1 minute capture of live Binance and Bybit spot tape (BTC, ETH and SOL): 63,529 public prints, 18,184 child orders, 43 reconstructed parent orders, zero feed errors.

**No copier.** Every test came back negative: match rates of 0.00-0.20 against same-tape baselines of 0.00-0.06, p-values 0.93-1.00, confidence 0.00-0.07.

The test was not blind. Re-running the detector on the same recording with a synthetic copier injected at 8 ms caught a copier reproducing 100% and 70% of a parent's children in every trial, and missed a 30% copier. It looked and found nothing.

Why: public tape has no participant ids and no order ids, and the window contained no equal-clip whale to copy. Size cohesion (the share of a parent's children within 2% of its median child size, which is what one machine splitting an order looks like) peaked at 0.263 across all 43 reconstructions. These are sequences that fit the parent rule, not proven single-hand orders.

Full numbers: [docs/RESULTS.md](docs/RESULTS.md). The negative result is the result.

## Bring your own fills

The identity of a copier cannot come from public data. It comes from the customer's own execution records, where the venue or broker supplies order ids and parent order ids. That is the product surface:

```bash
python3 -m ghost.customer --fills customer_fills.csv --tape data/live --out reports/BYOF.md
python3 -m ghost.customer --fills customer_fills.json --tape tape.jsonl --label "desk 3"
```

Ingestion takes CSV or JSON (a list of executions, or an object with an `executions`/`fills`/`rows` array). Required per execution: order id, timestamp, side, price, size, venue, symbol. Optional: parent order id.

It refuses to guess. A missing required column, a side that is not buy/sell, a zero price or size, or every execution sharing one timestamp each rejects the file with a row number and nothing is analysed. Warnings are reported rather than worked around: no parent-id column, partial parent-id coverage, timestamps too coarse for sub-second work.

Each parent is then tested on two channels - the customer's other child orders, and the recorded market tape for the same venue, pair and side - with the same lag-spectrum test, the same null model and the same report. Negative verdicts are published as prominently as positive ones.

### Worked example (synthetic)

```bash
python3 -m ghost.synth --out data/synthetic
python3 -m ghost.customer --fills data/synthetic/SYNTHETIC_customer_fills.csv \
  --tape data/synthetic/SYNTHETIC_tape_trades.jsonl --synthetic \
  --label "worked example (planted 8 ms copier)" --out reports/SYNTHETIC_BYOF.md
```

Generated data with a planted copier: parent P-A has 60 equal clips, 45 copied at +8 ms; P-B has 40 clips and no copier; P-C is unrelated flow. The result: P-A found (match rate 0.750, baseline 0.044, p=0.0, median lag 8.0 ms, consistency 1.0), P-B and P-C not found. Every artefact is named `SYNTHETIC_*`, the header says SYNTHETIC DEMO and the body carries a banner. It demonstrates the output format and is never a market finding.

Report: [docs/SYNTHETIC_WORKED_EXAMPLE.md](docs/SYNTHETIC_WORKED_EXAMPLE.md).

## Capture live data and run the public-data analysis

```bash
pip install -r requirements.txt
./run_demo.sh 5                        # 5 minutes of live tape, then analysis
python3 -m ghost.analyze --data data/live --top 8
python3 -m ghost.live --seconds 300    # live view, refreshes once a second
python3 -m http.server 8000 -d reports # browser view at /live.html
python3 -m unittest discover -s tests  # 24 tests
```

Data comes from Binance spot (`data-api.binance.vision`, `data-stream.binance.vision`) and Bybit spot (`stream.bybit.com`). No account, no API key, no order placement, no spend. `api.binance.com` returns 451 from some jurisdictions and `api.bybit.com` is country-blocked from others; the market-data-only hosts serve the same public feed.

## How the test works

A child order is a run of same-side prints no more than 2 ms apart. A parent order is a run of one side's child orders with no gap over 2 s, price not reversing, child size within 6x of the running median, at least 5 children and 200 ms of working time.

The follower test takes each of a parent's children as an anchor, finds same-side child orders that follow within 1000 ms at a matching size (3x) and price (10 bps), and builds a lag spectrum in 1 ms bins. The match rate is taken at the peak of that spectrum. Significance comes from 200 shuffled anchor sets drawn from the same pool and side, each scored by the best match anywhere in the lag spectrum, so searching 1000 bins cannot manufacture a hit. Lag consistency is the share of matched children within 2 ms of the median delay. Confidence combines the two.

## Limits

- Public tape carries no participant or order ids. On the public-data channel a copier is an anonymous cluster of executions, never a named firm.
- A negative verdict is not proof of absence: the power of the test depends on how many children a parent has and how dense the pool is. The power check measures this rather than assuming it.
- A single capture window is not a seven-day evidence run.
- Binance and Bybit tapes are analysed separately: the same order routed to both venues cannot be joined without order ids.

## Layout

```
ghost/model.py        normalised depth and trade events
ghost/book.py         L2 book built from depth deltas
ghost/feed/           Binance and Bybit connectors (depth + tape)
ghost/capture.py      multi-symbol recorder -> JSONL + manifests
ghost/reconstruct.py  child orders -> parent orders
ghost/follower.py     lag spectrum, match rate, null model, confidence
ghost/power.py        detection floor measured by injection on real tape
ghost/analyze.py      offline analysis -> RESULTS.md
ghost/latency.py      venue latency: REST, handshake, feed lag, cadence, delay cost
ghost/manipulation.py fleeting quotes, layering, imbalance reversals, sweep and reverse
ghost/fills.py        customer execution ingestion and validation
ghost/customer.py     bring-your-own-fills pipeline and report
ghost/synth.py        synthetic worked example (labelled everywhere)
tests/                unit tests (synthetic input, method proof only)
docs/                 measured results: RESULTS.md, MANIPULATION.md, LATENCY.md, worked example
```

## Licence

MIT - a research tool, meant to be read and extended. See [LICENSE](LICENSE).
