# SolGuard AI

SolGuard is a policy agent for Solana treasury operators and autonomous trading tools. It audits address-level exposure, screens new markets, and checks the output and routed liquidity of an executable swap before it will draft a transaction. Each decision opens into the market response, mainnet read, and policy thresholds it used.

Built for the [CoinGecko × Superteam Long Tail AI Agents track](https://superteam.fun/earn/listing/long-tail-ai-agents-with-coingecko-data). The project was started during the December 2026 hackathon.

- **Live deployment:** [https://solguard.kkcareer.top](https://solguard.kkcareer.top)
- **Live Solana Action (Blink):** `https://solguard.kkcareer.top/api/actions/rebalance` (`actions.json` hosted at root)
- **Demo walkthrough video (70s 1080p):** [https://x.com/thuxiaoxuesheng/status/2129634382373851248](https://x.com/thuxiaoxuesheng/status/2129634382373851248)

## Run locally

Requires Python 3.12 and Node.js 22.12 or later. npm is needed for a fresh frontend build.

```bash
./scripts/start
```

Open [http://127.0.0.1:8787](http://127.0.0.1:8787). The recorded treasury and pool scout load immediately. Click **Live** to query upstream APIs or pick a documented Marinade preset. Open any **Source** pill to see the exact endpoint, HTTP status, UTC timestamp, request or selector, JSON excerpt, and response hash.

Configuration is optional. Copy `.env.example` to this project's `.env` to add credentials or change providers. Use `SOLGUARD_PROXY=http://127.0.0.1:10808 ./scripts/start` if your Mac requires the local proxy. Set `SOLGUARD_REBUILD=1` to rebuild assets on start.

## What the agent does

- **Treasury.** Aggregates native SOL and owned SPL Token and Token-2022 accounts by mint. It checks the 45% concentration ceiling and 20% canonical stablecoin reserve floor. It marks incomplete valuations and can still prove a zero reserve when the account scans covered all balance types. A breach can produce a bounded USDC rebalance candidate. Program-controlled accounts surface a governance review.
- **Swap guard.** Obtains an exact-input quote from Jupiter Metis or Raydium, checks both mint accounts, compares expected and minimum output against CoinGecko USD references, and reads the exact pools in the route. Proposed, minimum, and reference amounts remain separate in the receipt.
- **Pool scout.** Interleaves trending and new pools. It filters by reported liquidity and weights observed mint controls, transfer-affecting extensions, thin liquidity, and turnover. Each score includes the observations and versioned policy.
- **Watchdog.** Polls configured wallets and discovery feeds. SQLite stores observation, market fetch, chain verification, policy evaluation, alert and proposal transitions. The dashboard polls the log every five seconds while the tab is open. Background sweeps default to five minutes.
- **Replay.** Uses timestamped responses captured from live services. Recorded decisions keep their original observation dates. Replay runs without upstream requests.

```mermaid
flowchart LR
    UI[React risk console] --> API[FastAPI port 8787]
    MCP[Stdio MCP server] --> API
    Blink[Solana Action client] --> API
    API --> Guard[Deterministic policy receipts]
    Watch[Periodic watchdog] --> Guard
    Guard --> CG[CoinGecko and GeckoTerminal]
    Guard --> RPC[Solana mainnet RPC]
    Guard --> DEX[Jupiter or Raydium]
    Guard --> Journal[SQLite activity journal]
    API --> Replay[Recorded response excerpts]
    API --> Signer[Unsigned transaction for signer review]
```

## How CoinGecko API is used

Set `COINGECKO_API_KEY` for the [Pro/Analyst API](https://pro-api.coingecko.com/api/v3). Set `COINGECKO_DEMO_API_KEY` for the [Demo API](https://api.coingecko.com/api/v3). With neither key, the app uses CoinGecko public listed endpoints and [GeckoTerminal](https://api.geckoterminal.com/api/v2) for on-chain data. Pro and Demo on-chain endpoints add the `/onchain` prefix to the paths below.

| Endpoint | Decision input |
| --- | --- |
| [`/simple/networks/solana/token_price/{mints}`](https://docs.coingecko.com/reference/onchain-simple-price) | Wallet valuations and independent swap reference prices |
| [`/networks/solana/tokens/{mint}/info`](https://docs.coingecko.com/reference/token-info-contract-address) | On-chain token metadata |
| [`/networks/solana/tokens/{mint}/pools`](https://docs.coingecko.com/reference/top-pools-contract-address) | Token context, reserves, 24h volume, base-token FDV and price change |
| [`/networks/solana/pools/multi/{pools}`](https://docs.coingecko.com/reference/pools-addresses) | Liquidity of each actual route pool |
| [`/networks/solana/trending_pools`](https://docs.coingecko.com/reference/trending-pools-network) and [`/networks/solana/new_pools`](https://docs.coingecko.com/reference/latest-pools-network) | Scout discovery |
| [`/coins/{id}`](https://docs.coingecko.com/reference/coins-id) and [`/coins/{id}/market_chart`](https://docs.coingecko.com/reference/coins-id-market-chart) | Listed coin details and the seven-day price chart |
| [`/networks/solana/pools/{pool}/ohlcv/hour`](https://docs.coingecko.com/reference/pool-ohlcv-chart) | Seven-day pool-close history when listed history is unavailable |
| [`/simple/price`](https://docs.coingecko.com/reference/simple-price) | Recently updated listed reference when an on-chain mint price is missing and the provider is available |

Effective output price equals input USD value divided by output units. Adverse deviation uses `(1 − minOutput × outputUSD / inputUSD) × 10,000`. The policy warns at 100 bps and blocks at 300 bps. Reported reserves approximate depth, and the largest route leg as a share of its pool triggers policy at 1% and 5%. A leg with incomplete denomination data uses the full input USD value as a conservative proxy. Missing, stale, or unverifiable evidence blocks transaction preparation.

Powered by [CoinGecko API](https://www.coingecko.com/en/api/). On-chain data by [GeckoTerminal](https://www.geckoterminal.com/).

## How Solana is used

- **Mainnet reads.** `getBalance`, `getTokenAccountsByOwner` for both token programs, and `getAccountInfo` with `jsonParsed` to verify each mint's decimals, authorities and relevant Token-2022 extensions. The audit covers the supplied address, including direct token accounts when applicable. Protocol-wide holdings, staked positions and assets owned by other governance addresses require separate coverage.
- **DEX quotes.** Set `JUPITER_API_KEY` for [Jupiter Metis Swap V1](https://developers.jup.ag/docs/swap/v1/get-quote). The keyless route uses the [Raydium Trade API](https://docs.raydium.io/sdk-api/trade-api). Jupiter's old Quote V6 and Lite hosts were retired. An active freeze authority blocks the trade, and an active mint authority normally warns. The canonical USDC issuer exception is visible on the receipt.
- **Unsigned transaction.** With Phantom or Solflare connected, a fresh `ALLOW` lets you request a serialized transaction bound to the supplied fee payer. The backend validates the signer and signature slots, then requires a successful mainnet simulation before returning it. A wallet or multisig still controls authorization. The watchdog writes bounded candidates and evidence, and the Action requires an on-curve signer.
- **Actions / Blinks.** `GET /actions.json` exposes the mapping. `GET /api/actions/rebalance` returns metadata, `OPTIONS` supplies CORS, and `POST /api/actions/rebalance` accepts `{"account":"<public key>"}` with optional `input_mint`, `output_mint`, and `amount` query parameters. With a successful live policy check and simulation, it returns a `type: transaction` response. A public Blink requires HTTPS and a client that renders [Solana Actions](https://solana.com/developers/docs/tools/actions).

## MCP

Run the FastAPI service first. Codex registration:

```bash
codex mcp add solguard -- node "$PWD/mcp/server.mjs"
```

Claude Code:

```bash
claude mcp add --transport stdio solguard -- node "$PWD/mcp/server.mjs"
```

For Cursor, add `solguard` under `mcpServers` with `"command": "node"` and `"args": ["/absolute/path/to/solguard-ai/mcp/server.mjs"]`. Set `SOLGUARD_URL` in the MCP process environment if the API runs elsewhere.

| Tool | Input |
| --- | --- |
| `audit_solana_treasury` | `address` |
| `check_solana_swap_safety` | `input_mint`, `output_mint`, `amount` |
| `scout_long_tail_solana_pools` | Empty object |
| `draft_rebalance_action` | `account`, `input_mint`, `output_mint`, `amount` |

Amounts are decimal strings in token units. Tool calls read live evidence. Drafts are unsigned and expire with the underlying blockhash.

## Verify and recapture

```bash
.venv/bin/python -m pip install -r requirements-dev.txt
.venv/bin/python -m pytest -q
npm --prefix frontend run build
.venv/bin/python -m scripts.smoke
SOLGUARD_PROXY=http://127.0.0.1:10808 .venv/bin/python -m scripts.smoke --unsigned
```

For a new real replay capture, run `.venv/bin/python -m scripts.capture --fresh`. Omit `--fresh` to resume completed sections from `.local/capture.checkpoint.json`. Capture checkpoints are written atomically. Upstream requests are paced and cache overlapping reads. Each process pauses a host after gate responses such as HTTP 429 and avoids re-requesting that host. Use `SOLGUARD_PAUSED_HOSTS` to preserve an operator pause across process restarts.

The included replay (`data/recorded_demo_snapshot.json`) captures a complete live run using CoinGecko Analyst Pro and Solana Mainnet RPC: the Marinade DAO treasury audit ($3.28M priced across 14 mints), six screened trending/new Solana pools, an approved `1 SOL → USDC` swap check (`ALLOW`, 59.5 bps adverse deviation), and an oversized `100,000 SOL → USDC` swap check (`BLOCK`, 5,629 bps deviation and 63.8% pool depth). The replay activity sequence follows recorded API timestamps.

## Deploy on Ubuntu

Keep a single Uvicorn worker so the watchdog and provider pacing stay in one process. Build once using `npm --prefix frontend ci && npm --prefix frontend run build` or transfer the local `frontend/dist/`. On the server, set `SOLGUARD_PUBLIC_URL=https://your-domain.example` in the project `.env` and give the service user write access to `data/` for SQLite. Run `./scripts/start` under systemd and proxy HTTPS to `127.0.0.1:8787`. Preserve `data/recorded_demo_snapshot.json` and the frontend build when copying the project.

## Screenshots and walkthrough

| Treasury Risk Console (`BLOCK`) | Show-the-API X-Ray Drawer |
| --- | --- |
| ![Treasury audit](docs/screenshots/treasury.png) | ![X-Ray drawer](docs/screenshots/xray.png) |
| **Swap Safety Guard (`ALLOW` vs `BLOCK`)** | **Long-Tail Pool Scout** |
| ![Swap guard](docs/screenshots/swap-guard.png) | ![Pool scout](docs/screenshots/pool-scout.png) |

| Time | Walkthrough |
| --- | --- |
| 0:00–0:45 | Open [https://solguard.kkcareer.top](https://solguard.kkcareer.top). Review the Marinade DAO treasury audit and inspect the largest priced position + mint authorities. |
| 0:45–1:30 | Switch to **Pool scout**, inspect a screened long-tail Solana pool, and open **Show the API** to verify the exact CoinGecko endpoint, HTTP status, UTC timestamp, and SHA-256 response hash. |
| 1:30–2:30 | Compare **Swap guard** `1 SOL → USDC` (`ALLOW`) vs `100,000 SOL → USDC` (`BLOCK`) and verify live unsigned Solana v0 transaction generation via `/api/actions/rebalance`. |
| 2:30–3:00 | Show the **Agent log** SQLite watchdog timeline and the 4-tool stdio MCP server (`mcp/server.mjs`). |
