#!/usr/bin/env bash
# GHOST demo: capture live public data, then analyse it.
set -euo pipefail
cd "$(dirname "$0")"
MINUTES="${1:-5}"
echo "capturing ${MINUTES} minutes of public tape (Binance + Bybit spot)..."
python3 -m ghost.capture --seconds $((MINUTES*60)) --out data/live
echo
echo "analysing..."
python3 -m ghost.analyze --data data/live --top 6
echo
echo "results: reports/RESULTS.md   analysis: reports/analysis.json"
echo "live view: python3 -m ghost.live --seconds 300   then serve reports/ with http.server"
