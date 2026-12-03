# TailScope — Solana Long-Tail Screener

**Track:** Trading & Financial Markets — [Long Tail hackathon](https://superteam.fun/earn/listing/long-tail-trading-and-financial-markets-with-coingecko-data/) (CoinGecko API × Superteam, 1–15 Dec 2026).

TailScope scans trending and new Solana pools through the CoinGecko onchain API and gives every token an **explainable risk score (0–100)** plus a **decision — PASS / WATCH / AVOID** — with each rule that fired written into a decision log you can export as JSON or CSV. It answers the track's judging lens directly: *are the numbers right, and is the risk visible?*

![TailScope scan — 40 Solana pools scored](web/screenshots/scan-results.png)

## Quickstart

```bash
git clone https://github.com/onvavite/tailscope.git
cd tailscope
python3 -m tailscope          # serves http://127.0.0.1:8000
```

Then open http://127.0.0.1:8000, press **Scan now**, or open http://127.0.0.1:8000/?scan=1 for an instant scan. No build step, no dependencies, no API key needed.

```bash
python3 -m unittest discover -s tests -v   # 56 tests, stdlib only
```

## How CoinGecko API is used

CoinGecko API data is the core of the product: every number on screen comes from it.

| Endpoint | Use |
|---|---|
| `GET /onchain/networks/solana/trending_pools` | The scan's main feed: price, liquidity (`reserve_in_usd`), 24h volume, FDV, market cap, 24h price change, pool age, DEX |
| `GET /onchain/networks/solana/new_pools` | Second feed: the newest Solana pools (degrades to trending-only if it fails) |
| `GET /onchain/networks/solana/tokens/{address}` | Pre-swap check enrichment — Analyst plan only (see below) |
| `GET /onchain/networks/solana/tokens/{address}/top_holders` | Holder concentration — Analyst plan only |
| `GET /onchain/networks/solana/tokens/{address}/pools` | Token pools — Analyst plan only |

**Free public plan vs Analyst key.** The scan runs entirely on the free public API — no key required. The token-level endpoints answer HTTP 401 without a key; TailScope never crashes on that and never invents the missing values. Each unverifiable check is labelled **"not verified"** in the decision log and carries an explicit +5. Set `COINGECKO_API_KEY` (in `.env` or the environment, see `.env.example`) and the client sends `x-cg-pro-api-key`, unlocking holder and authority data so the real penalties apply instead of the "not verified" ones.

**Live endpoint audit (verified 3 Dec 2026, no key):** `trending_pools` 200 (20 pools); `new_pools` 200 but intermittently 401 under bursts (free-tier rate limit — the scan retries once after 5 s); all four token-level endpoints 401 (Analyst only). The client caches for 60 s and keeps at most one upstream call per 2 s.

Data by CoinGecko — attribution is shown in the header and footer of the app, per the [CoinGecko attribution guide](https://brand.coingecko.com).

## How Solana is used

- **Network:** every query targets CoinGecko's `solana` onchain network id.
- **Assets:** Solana mint addresses identify tokens; pool addresses and DEX ids (Raydium, Orca, Meteora, pump.fun…) identify where they trade.
- **Risk signals are Solana-native:** mint/freeze authority status, holder concentration, pool age and liquidity on Solana DEXes.
- **Read-only:** TailScope never connects a wallet, never signs and never sends a transaction. It reads public onchain market data and scores it.

## How the score works

Score 0 (lowest risk) to 100 (highest risk), capped at 100. Decision: 0–29 **PASS**, 30–59 **WATCH**, 60–100 **AVOID**.

| Rule | Points |
|---|---|
| Liquidity below $10k / $50k / $200k | +25 / +12 / +5 |
| 24h volume / liquidity below 0.05 (dead market) | +15 |
| Price down more than 30% in 24h | +10 |
| Pool younger than 24h / 7 days | +15 / +7 |
| Top holder above 30% of supply | +20 |
| Top 10 holders above 60% | +10 |
| Mint authority still active | +15 |
| Freeze authority still active | +10 |
| FDV / market cap above 5 | +5 |
| Each check the plan cannot verify (holders, mint/freeze authority) | +5, labelled "not verified" |

On the free public plan every token starts at +15 unverified (holders +5, mint authority +5, freeze authority +5) — the log says so plainly instead of pretending the checks passed. The rules are deterministic and pinned by tests in `tests/test_scoring.py`.

## What is in this repo

```
tailscope/
  coingecko.py     CoinGecko client: TTL cache, soft rate limit, honest 401 degradation
  scoring.py       Deterministic scoring engine (rules + PASS/WATCH/AVOID)
  decision_log.py  Append-only decision journal, JSON + CSV export
  server.py        Stdlib HTTP server: static frontend + /api/* routes
web/
  index.html app.js styles.css   Static frontend, no build step
  screenshots/scan-results.png   Live scan capture (3 Dec 2026)
tests/  fixtures/                56 stdlib unittest tests, offline fixtures
```

**Local API:** `GET /api/scan` (score trending + new pools), `GET /api/token/<address>` (pre-swap check), `GET /api/decision-log`, `GET /api/decision-log.csv`, `GET /api/health`.

## Demo video

Coming before the 15 Dec 2026 submission deadline (max 3 minutes, link to be added here).

## Status

Built 3 Dec 2026 during the hackathon window. See [STATUS.md](STATUS.md) for the verified facts, test evidence and known limits.

## License

MIT. Scores are research signals, not investment advice. Never commit a real API key — use `.env` (see `.env.example`).
