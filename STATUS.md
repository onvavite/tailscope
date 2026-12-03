# TailScope — STATUS (repo)

Built 3 Dec 2026 for the Long Tail hackathon (CoinGecko API × Superteam),
track Trading & Financial Markets. All facts below were verified live on
3 Dec 2026; nothing is estimated.

## Verified facts

- Hackathon: build 1–15 Dec 2026, submissions close 15 Dec 23:59 UTC,
  results 22 Dec 2026. Source: https://superteam.fun/earn/hackathon/long-tail
  and https://superteam.fun/earn/listing/long-tail-trading-and-financial-markets-with-coingecko-data/
- Prizes (this track): 1st $3,000 USDC + 1-year Lite plan ($5,988);
  2nd $2,000 USDC + Lite; 3rd $1,250 USDC + Lite; 4th/5th 1-year Analyst
  plan ($1,548), no cash. 5 winners per track, 20 total.
- Complimentary Analyst key: form https://tally.so/r/4arjxO before
  12 Dec 23:59 UTC; 500k calls, 500 RPM, free until 31 Dec 2026.
  The form requires a Superteam Earn profile link — see the workspace
  STATUS.md for the blocking step (no profile exists yet).

## Live endpoint audit (3 Dec 2026 ~10:40 UTC, no API key)

| Endpoint | Result |
|---|---|
| `GET /api/v3/ping` | 200 `{"gecko_says":"(V3) To the Moon!"}` |
| `GET /onchain/networks/solana/trending_pools` | 200, 20 pools |
| `GET /onchain/networks/solana/new_pools` | 200, but intermittently 401 under bursts (free-tier rate limit, not a paywall) |
| `GET /onchain/networks/solana/tokens/{address}` | 401 — Analyst plan required |
| `GET /onchain/networks/solana/tokens/{address}/pools` | 401 — Analyst plan required |
| `GET /onchain/networks/solana/tokens/{address}/top_holders` | 401 — Analyst plan required |
| `GET /onchain/networks/solana/pools/{address}` | 401 — Analyst plan required |

## Test evidence (3 Dec 2026)

- `python3 -m unittest discover -s tests -v` → **56 tests, OK**
  (24 client tests incl. fixtures + 32 scoring tests incl. edge cases).
- Live server test: `python3 -m tailscope` → `GET /api/scan` returned
  **40 results** (20 trending + 20 new), top scores 70 AVOID;
  `GET /api/token/F48FcVZSX7yj17mN8ig4GQKY6gM4QK3gzRgxTrTegam4`
  returned score 37 WATCH with 5 fields honestly listed as unverified;
  `GET /api/decision-log.csv` returned 42 lines (header + 41 decisions).
- Screenshot: `web/screenshots/scan-results.png` (40 pools scored, 3 Dec 2026).

## Known limits

- On the free public plan, holder concentration and mint/freeze authority
  are never verifiable: every token carries +15 "not verified" in its
  score. An Analyst key (via `COINGECKO_API_KEY`) removes that penalty
  and applies the real holder/authority rules.
- `new_pools` can answer 401 when the free tier is rate-limited; the scan
  retries once after 5 s and otherwise degrades to trending-only.
- "Pool age 0.0h" on brand-new pump.fun pools is real data: those pools
  were created minutes before the scan.
- Demo video (≤ 3 min) still to record before submission.
