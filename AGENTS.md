# AGENTS.md — Universal Agent Instructions (v3.2)

This repository implements the **Pluang Long-Term Wealth Compounding & Execution-Safe Portfolio System (v3.2)**.
**Antigravity**, **OpenAI Codex CLI**, **OpenCode**, **Cursor**, **Windsurf**, **Cline**, **Gemini CLI**, and any MCP-capable agent operating in this workspace MUST read and follow [GEMINI.md](./GEMINI.md) as the authoritative policy specification.

## 1. Mandatory Startup Context
Before analyzing stocks, auditing allocations, or recommending trades, load:
1. `./GEMINI.md` — Master v3.2 policy, capital-size position tiers, Indonesian tax hurdles, valuation-aware overweight/deposit routing, Pluang (`PALN` / `IDX`) constraints, MCP warm-up discipline, and execution safety rules.
2. `~/.config/pluang-agent/portfolio_config.json` (fall back to `./portfolio_config.example.json` if missing — validate via `python3 config_v3.py`).
3. `~/.config/pluang-agent/watchlist.json`, `~/.config/pluang-agent/swing_journal.json`, and `~/.config/pluang-agent/portfolio_snapshots.json` (when present).

## 2. Hard Non-Negotiable Guardrails
- **Execution Safety (`execution_safety.py`):** Default mode is `READ_ONLY`. NEVER invoke `pluang` order placement or cancellation tools (`us_stocks_place_*`, `us_stocks_cancel_*`, `indo_stocks_place_*`, `indo_stocks_cancel_*`, `crypto_*`) unless the user explicitly confirms in-chat with exact **ticker, exchange, side, quantity/amount, order type, limit/stop price, and validity** AND live quote/account checks pass (`<= 0.5%` drift, fresh timestamps, kill switch `false`).
- **Asset Scope:** Individual non-leveraged **US Stocks (`PALN`)** and **Indonesian IDX Stocks** only. `allow_etfs: false` — **NO ETFs, options, margin/leverage, or crypto**.
- **IDX Order Constraints:** Direct IDX agent orders are **`LIMIT` only**, **100-share lots**, **`DAY` / `SESSION` validity only** (no `MARKET`, no `GTC`, no SL/TP legs). Always check live `lot`, `tick`, and `ARB/ARA` bands via `pluang:indo_stocks_get_order_config` first, and save any placement `refId` for cancellations.
- **`idx` MCP Discipline:** Never use `idx_astro` or unverified `idx_bandar*` heuristics for investment decisions, and never accept or log Stockbit credentials in chat.
- **Data Integrity:** Always separate **Verified Financial Data**, **Analyst Estimates**, **Agent Calculations**, **Assumptions**, and **Missing Data**. Never issue `STRONG BUY` when critical data is missing or stale.
- **No Silent Relaxation:** Never weaken protected limits in `~/.config/pluang-agent/portfolio_config.json` without explicit user confirmation.

## 3. Core CLI & Python Engines
All calculations and integrity checks run locally using Python 3.11+ standard library modules (plus `yfinance` / `idx` for wide screening):
```bash
python3 config_v3.py                                         # Validate config integrity
python3 dashboard.py --json                                  # Live/snapshot allocation, HHI, caps & risk audit
python3 market_screener.py --limit 5 --deterioration --idx   # Zero-token 2,200+ US + IDX scan + 2Q thesis check
python3 performance.py                                       # TWR, XIRR, CAGR, drawdown, FX & benchmark attribution
python3 watchlist_sync.py                                    # Auto-sync core/swing/watchlist support levels
python3 -m unittest discover -s tests -v                     # Run full unit & execution-safety test suite
```

## 4. Expected MCP Servers
Ensure these MCP servers are configured in your agent client (see [README.md](./README.md#multi-agent-setup-guide) for exact per-agent setup):
- `pluang` (`https://mcp.pluang.com/mcp`) — Live holdings, buying power, quotes, technicals, fundamentals, IDX order config, execution
- `idx` (`idx mcp`) — Offline KSEI ownership mirror, IDX screeners, financials, holidays, Kontan/CNBC news (48 tools)
- `sec-edgar` (`sec-edgar-mcp`) — Official SEC 10-K/10-Q/8-K/Form 4 filings and XBRL metrics
- `yahoo-finance` (`yfinance-mcp`) — Global quotes, history, valuation, earnings calendars, `^SP500TR`, `^JKSE`, `USDIDR=X`
- `alphavantage` *(optional)* — News sentiment, transcripts, commodities, macro series
