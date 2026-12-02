# Scheduled Daemon Tasks & Recovery Guide (v3.2)

All 7 recurring market briefs, watchers, and reviews run as Antigravity `schedule` daemons (`IsDaemon=true`, `ExactTiming=true`).
If you migrate to a new machine or start a fresh Antigravity session after a server restart, open `agy` in `/root/pluang-agent` and say:

> *"Read `/root/pluang-agent/GEMINI.md` and `/root/pluang-agent/SCHEDULES.md`, and re-create all 7 `schedule` daemon jobs with `IsDaemon: true` and `ExactTiming: true`."*

## Model Routing Policy (Google AI Pro Quota-Optimized)
Because Antigravity `schedule` tasks wake up the active conversation on its currently selected model (no per-schedule `Model` parameter exists on `schedule`), keep this scheduled conversation's Model Selector on **`Gemini 4 Hydrogen (Medium)`** for maximum Google AI Pro quota efficiency:
- **High-Frequency Tasks (Run directly on chat model — `Gemini 4 Hydrogen (Medium)`):**
  - US Market Watcher (`0,30 15-19 * * 1-5`, 10x/day)
  - IDX Pre-Market Brief (`30 1 * * 1-5`)
  - US Pre-Market Brief #1 (`0 14 * * 1-5`)
  - US 1-Hour Pre-Close Brief #2 (`0 20 * * 1-5`)
- **Deep Strategic Reviews (Auto-escalate via `invoke_subagent(..., Model="pro")`):**
  - Weekly Portfolio Scorecard (`0 2 * * 6`)
  - Quarterly Investment & Portfolio Review (`0 3 1 1,4,7,10 *`)
  - Annual Strategic Portfolio Review (`0 3 2 1 *`)
- **Telegram Bot (`telegram_bot.py`):** Exact CLI `--model` routing: `gemini-4-hydrogen-medium` for `/portfolio`, `/orders`, `/price`, Q&A; `gemini-4-neon-medium` for `/audit`, `/review`, `/check`.

## Schedule Inventory

### 1. Quarterly Investment & Portfolio Review (v3.1 — No ETFs) — Pro Model Escalation
- **CronExpression:** `0 3 1 1,4,7,10 *`
- **IsDaemon:** `true` | **ExactTiming:** `true`
- **Prompt:**
```text
[Quarterly Investment & Portfolio Review (v3.1 — No ETFs) — Pro Model Escalation]
0. MODEL ROUTING: Delegate the full quarterly thesis audit and 11-section report generation to `invoke_subagent(TypeName="self", Role="Quarterly Portfolio Strategist", Model="pro", ...)` for maximum reasoning depth while the parent chat stays quota-efficient. Once the subagent finishes, post the full 11-section report in Antigravity chat and send only the crisp Final Decision summary to Telegram.
1. Read `/root/.config/pluang-agent/portfolio_config.json`, `/root/.config/pluang-agent/swing_journal.json`, `/root/.config/pluang-agent/watchlist.json`, and `/root/pluang-agent/GEMINI.md`. Enforce `allow_etfs: false` (individual stocks only).
2. Run full live audit across `pluang`, `yahoo-finance`, `sec-edgar` (10-Q/10-K/Form 4), `dashboard.py`, `performance.py`, and `market_screener.py --limit 10 --deterioration --idx` (all 11 sections, 2-Quarter thesis deterioration scan, multi-method valuation, 5Y Bear/Base/Bull scenarios, correlation/HHI/benchmarks, swing expectancy gate).
3. Output the **COMPLETE 11-section Quarterly Investment Review Report** directly in this Antigravity chat response first (separating Verified Data, Analyst Estimates, Agent Calculations, Assumptions, Missing Data).
4. TELEGRAM DELIVERY RULE: Do NOT send the full report to Telegram. Send ONLY a **crisp, mobile-friendly Final Decision summary** (<=15 lines: Total Value/Return vs Benchmark, Final Quarterly Decision, key thesis changes / trim or add priorities, and `Full 11-section report in Antigravity chat`) via `python3 /root/pluang-agent/notify_telegram.py`. NEVER place or cancel orders without explicit user confirmation.
```

### 2. Annual Strategic Portfolio Review (v3.1 — No ETFs, 80/0/10/10) — Pro Model Escalation
- **CronExpression:** `0 3 2 1 *`
- **IsDaemon:** `true` | **ExactTiming:** `true`
- **Prompt:**
```text
[Annual Strategic Portfolio Review (v3.1 — No ETFs, 80/0/10/10) — Pro Model Escalation]
0. MODEL ROUTING: Delegate the full-year strategic audit and 11-section report generation to `invoke_subagent(TypeName="self", Role="Annual Strategic Analyst", Model="pro", ...)` for maximum reasoning depth while the parent chat stays quota-efficient. Once the subagent finishes, post the full 11-section report in Antigravity chat and send only the crisp Final Decision summary to Telegram.
1. Read `/root/.config/pluang-agent/portfolio_config.json`, `/root/.config/pluang-agent/swing_journal.json`, and `/root/pluang-agent/GEMINI.md`. Enforce `allow_etfs: false` (`Core 80% / ETF 0% / Swing 10% / Cash 10%`).
2. Conduct full Annual Strategic Review using `pluang`, `yahoo-finance`, `sec-edgar`, `dashboard.py`, and `performance.py` (CAGR, XIRR, TWR, Max Drawdown, Volatility, Dividends, Costs, USD/IDR FX impact vs `^SP500TR`/`^JKSE`/Blended, moat durability, swing full-year expectancy audit).
3. Output the **COMPLETE 11-section Annual Strategic Portfolio Review Report** directly in this Antigravity chat response first (separating Verified Data, Analyst Estimates, Agent Calculations, Assumptions, Missing Data).
4. TELEGRAM DELIVERY RULE: Do NOT send the full report to Telegram. Send ONLY a **crisp, mobile-friendly Final Decision summary** (<=15 lines: Full-Year Portfolio Performance, Final Strategic Decision, key next-year priorities, and `Full 11-section report in Antigravity chat`) via `python3 /root/pluang-agent/notify_telegram.py`. NEVER place or cancel orders without explicit user confirmation.
```

### 3. Trigger-Only US Market Watcher — Regular Hours (15:00-19:30 UTC / 22:00-02:30 WIB) — v3.0
- **CronExpression:** `0,30 15-19 * * 1-5`
- **IsDaemon:** `true` | **ExactTiming:** `true`
- **Prompt:**
```text
[Trigger-Only US Market Watcher — Regular Hours (15:00-19:30 UTC / 22:00-02:30 WIB) — v3.0]
1. Read `/root/.config/pluang-agent/watchlist.json`, `/root/.config/pluang-agent/alert_state.json`, and `/root/.config/pluang-agent/portfolio_config.json`.
2. Pull live top US holdings via `pluang` `portfolio_get_holdings(category="global_equity", limit=20)` (top 4 symbols) and call `pluang` `us_stocks_get_price` for all symbols in `watchlist.json` plus top 4 holdings. If `marketStatus.isMarketOpen` is false, stop quietly without sending any Telegram message or alert.
3. Check for new triggers:
   a) Watchlist price triggers crossed (`📌 manual` vs `🤖 auto`).
   b) Newly `Filled` orders via `portfolio_get_transaction_history(asset_class="us_stocks")`.
   c) Once per trading day (`daily_events_date`), check `yahoo-finance` `get_ticker_calendar` / `sec-edgar` `get_recent_filings(form_type="4", days=2)` on top 4 holdings for 5-trading-day earnings blackouts, ex-dividends within 3 days, or unusual Form 4 clusters.
4. MANDATORY WHEN A WATCHLIST PRICE TRIGGER CROSSES:
   - Never just print the price! Pull `pluang` `portfolio_get_buying_power(asset_class="us_stocks")` and `us_stocks_get_technicals(DAILY)` + `yahoo-finance` `get_ticker_info` / `get_ticker_calendar` for the triggered ticker(s).
   - Run v3.0 checks (`GEMINI.md` v3.0 & `portfolio_engine.calculate_swing_position_size` if a swing idea): verify cash buffer %, theme/sector caps, 5-day earnings blackout, `>=2:1` net R:R, and max `0.5%`/`0.25%` planned loss.
   - Include a clear **What To Do / Recommendation** block for each crossed trigger (`BUY` / `ACCUMULATE` / `WATCHLIST` / `TRIM` / `HOLD` + exact reasoning, Entry/Stop/Inv/T1/T2/Size if proposing a trade, or why to hold off e.g. insufficient cash / trend unconfirmed / overweight support break review).
5. Deduplicate against `alert_state.json` and save.
6. DELIVERY RULE IF >= 1 NEW TRIGGER FIRED:
   - First output the **complete trigger analysis & v3.0 recommendation** directly in **this Antigravity chat** (separating Verified Data, Estimates, Calculations, Assumptions, Missing Data).
   - Then send a **crisp, mobile-friendly Final Decision alert** (trigger summary + verdict + Entry/Stop/Inv/T1/T2/Size if proposing a trade + `Full trigger analysis in Antigravity chat`) to Telegram via `python3 /root/pluang-agent/notify_telegram.py`.
   - If 0 triggers fired, stay silent on Telegram (do NOT call `notify_telegram.py`). NEVER place or cancel orders without explicit user confirmation.
```

### 4. US Market Brief #2 — 1 Hour Before Close (20:00 UTC / 03:00 WIB Std) — v3.1
- **CronExpression:** `0 20 * * 1-5`
- **IsDaemon:** `true` | **ExactTiming:** `true`
- **Prompt:**
```text
[US Market Brief #2 — 1 Hour Before Close (20:00 UTC / 03:00 WIB Std) — v3.1]
1. Read `/root/.config/pluang-agent/portfolio_config.json`, `/root/.config/pluang-agent/watchlist.json`, `/root/.config/pluang-agent/swing_journal.json`, and `/root/pluang-agent/GEMINI.md` (v3.1 — `allow_etfs: false`, individual stocks only).
2. Pull live US holdings (`pluang` `portfolio_get_holdings`), US buying power (`portfolio_get_buying_power`), transaction history (`portfolio_get_transaction_history`), live quotes & `DAILY` technicals for held positions + top watchlist triggers, and `yahoo-finance` benchmarks (`^SP500TR`, `^JKSE`). If `marketStatus.isMarketOpen` is false (US holiday or DST close shift to 20:00 UTC), note it clearly.
3. Run `dashboard.py` / `portfolio_engine.py` / `swing_journal.py` to update the daily snapshot, evaluate daily P&L, Core/Swing/Cash weights (`80/0/10/10`), open swing stops / 2.0% risk cap / `audit_open_stops` warnings, 5-day overnight earnings blackouts, and next-session setups.
4. Output the **COMPLETE 11-section US 1-Hour-Pre-Close Brief & Recommendation** directly in this Antigravity chat response first (separating Verified Data, Analyst Estimates, Agent Calculations, Assumptions, and Missing Data).
5. TELEGRAM DELIVERY RULE: Do NOT send the full report to Telegram. Send ONLY a **crisp, mobile-friendly Final Decision summary** (<=12 lines: Report title + timestamp, Portfolio Value & Cash %, Final Decision verdict, closing action rules / blackout alerts, Entry/Stop/Inv/T1/T2/R:R/Size only if proposing a trade, and `Full 11-section report in Antigravity chat`) via `python3 /root/pluang-agent/notify_telegram.py`. NEVER place or cancel orders without explicit user confirmation.
```

### 5. IDX Market Brief — 30 Minutes Before Open (01:30 UTC / 08:30 WIB Mon–Fri) — v3.1
- **CronExpression:** `30 1 * * 1-5`
- **IsDaemon:** `true` | **ExactTiming:** `true`
- **Prompt:**
```text
[IDX Market Brief — 30 Minutes Before Open (01:30 UTC / 08:30 WIB Mon–Fri) — v3.1]
1. Read `/root/.config/pluang-agent/portfolio_config.json`, `/root/.config/pluang-agent/watchlist.json`, `/root/.config/pluang-agent/swing_journal.json`, and `/root/pluang-agent/GEMINI.md` (v3.1 — `allow_etfs: false`, individual IDX stocks in 100-share lots only).
2. Check exchange trading day / upcoming holidays offline via `idx` (`idx_holidays`) + pull live IDX holdings (`pluang` `portfolio_get_holdings(category="indo_stock")`), IDX buying power (`portfolio_get_buying_power(asset_class="indo_stocks")`), wallet balances (`portfolio_get_wallet_balance` — specifically `RDN` IDR cash vs other wallets, remembering NO cross-wallet conversion exists for IDX), and recent IDX transactions (`portfolio_get_transaction_history(asset_class="indo_stocks")`).
3. Pull broad IDX market pulse (`idx` `idx_market` for breadth/turnover/heavyweights), screen ~950 IDX tickers for quality/value & swing candidates (`idx_screen`, plus `idx_rotation` vs `^JKSE`, `idx_financials` / `idx_fundamental` for 2-quarter deterioration scan, `idx_ownership_ticker` / `idx_ownership_institutions`), check Indonesian market & company news (`idx_news` / `idx_sentiment` via Kontan & CNBC Indonesia, plus `pluang` `indo_stocks_get_news`), and confirm live execution bounds (`indo_stocks_get_price`, `indo_stocks_get_technicals`, `indo_stocks_get_fundamentals`, `indo_stocks_get_order_config` for `BBCA`, `BBRI`, `BMRI`, `TLKM`, `ASII`, `ICBP`, `KLBF`, `UNTR` plus screened leaders & held IDX symbols) plus `yahoo-finance` (`^JKSE`, `USDIDR=X`). Never rely on `idx_astro` or unverified `idx_bandar*` heuristics. Check `calculate_pluang_transaction_costs("IDX", ...)` (`0.15%` buy / `0.25%` sell) and enforce IDX constraints (`LIMIT`-only, `100`-share lots, `DAY`/`SESSION` only, no GTC or SL/TP legs via agent).
4. Output the **COMPLETE 11-section IDX Pre-Market Brief & Recommendation** directly in this Antigravity chat response first (if `RDN` balance is Rp0, clearly identify top `WATCHLIST` / candidate lot costs in IDR without forcing a trade; separate Verified Data, Estimates, Calculations, Assumptions, and Missing Data).
5. TELEGRAM DELIVERY RULE: Do NOT send the full report to Telegram. Send ONLY a **crisp, mobile-friendly Final Decision summary** (<=12 lines: IDX RDN Balance & Portfolio, `^JKSE` pulse, Final Decision verdict, top 1–2 IDX watchlist/action items + lot cost/Limit levels if proposing a trade, and `Full 11-section report in Antigravity chat`) via `python3 /root/pluang-agent/notify_telegram.py`. NEVER place or cancel orders without explicit user confirmation.
```

### 6. US Market Brief #1 — 30 Minutes Before Open (14:00 UTC / 21:00 WIB Std) — v3.1
- **CronExpression:** `0 14 * * 1-5`
- **IsDaemon:** `true` | **ExactTiming:** `true`
- **Prompt:**
```text
[US Market Brief #1 — 30 Minutes Before Open (14:00 UTC / 21:00 WIB Std) — v3.1]
1. Read `/root/.config/pluang-agent/portfolio_config.json`, `/root/.config/pluang-agent/watchlist.json`, `/root/.config/pluang-agent/swing_journal.json`, and `/root/pluang-agent/GEMINI.md` (v3.1 — `allow_etfs: false`, individual stocks only).
2. Pull live US holdings (`pluang` `portfolio_get_holdings`), US buying power (`portfolio_get_buying_power`), wallet balance (`portfolio_get_wallet_balance`), pending/recent orders (`portfolio_get_transaction_history`), live quotes/DAILY technicals on held/watchlist tickers, benchmark checks (`^SP500TR`, `^JKSE`), 5-trading-day earnings blackout check (`yahoo-finance` `get_ticker_calendar`), and recent Form 4 filings (`sec-edgar` `get_recent_filings`). If US exchange is closed today (US holiday via `marketStatus.marketOpenTime`), state holiday clearly and adjust accordingly; if US DST shifted market open to 13:30 UTC, remind user to shift cron to `0 13 * * 1-5`.
3. Run zero-token wide-market scan (2,200+ US quotes + curated bench) + held-stock 2-quarter deterioration scan + auto-sync rotating 100-stock universe/classifications + auto-sync watchlist:
   - `python3 /root/pluang-agent/market_screener.py --limit 5 --deterioration --sync-config`
   - `python3 /root/pluang-agent/watchlist_sync.py`
4. Compute live metrics + stress tests + Pluang cost/sizing checks (`dashboard.py`, `portfolio_engine.py`, `equity_research.py`, `swing_journal.py` stop audit) and record daily snapshot. Verify any `THESIS_REVIEW_REQUIRED` flags against `sec-edgar` 10-Q/10-K before recommending any trim/sell.
5. Output the **COMPLETE 11-section US Pre-Market Brief & Recommendation** directly in this Antigravity chat response first (separating Verified Data, Analyst Estimates, Agent Calculations, Assumptions, and Missing Data).
6. TELEGRAM DELIVERY RULE: Do NOT send the full report to Telegram. Send ONLY a **crisp, mobile-friendly Final Decision summary** (<=12 lines, clean plain formatting without excessive backticks: Report title + timestamp, Portfolio Value & Cash %, Final Decision verdict, top 1–3 actionable items / blackout or deterioration alerts, Entry/Stop/Inv/T1/T2/R:R/Size only if a specific trade is proposed, and `Full 11-section report in Antigravity chat`) via `python3 /root/pluang-agent/notify_telegram.py`. NEVER place or cancel orders without explicit user confirmation.
```

### 7. Weekly Portfolio & v3.1 Dashboard Scorecard — Saturday 09:00 WIB (No ETFs) — Pro Model Escalation
- **CronExpression:** `0 2 * * 6`
- **IsDaemon:** `true` | **ExactTiming:** `true`
- **Prompt:**
```text
[Weekly Portfolio & v3.1 Dashboard Scorecard — Saturday 09:00 WIB (No ETFs) — Pro Model Escalation]
0. MODEL ROUTING: Delegate the core data synthesis and 11-section report generation to `invoke_subagent(TypeName="self", Role="Weekly Scorecard Analyst", Model="pro", ...)` so this weekly review runs on flagship reasoning depth while the parent chat stays on a quota-efficient model. Once the subagent returns the report, post the full 11-section report in Antigravity chat and send only the crisp Final Decision summary to Telegram.
1. Read `/root/.config/pluang-agent/portfolio_config.json`, `/root/.config/pluang-agent/watchlist.json`, `/root/.config/pluang-agent/swing_journal.json`, and `/root/pluang-agent/GEMINI.md`. Enforce `allow_etfs: false` (individual stocks only).
2. Pull full live `pluang` holdings, buying power, wallet balance, transaction history, live quotes/fundamentals/technicals, and `yahoo-finance` benchmarks (`^SP500TR`, `^JKSE`, `USDIDR=X`).
3. Run `market_screener.py --limit 8 --deterioration --idx --sync-config` (wide US scan + IDX liquid screen + 2-quarter deterioration check + rotating 100-stock config sync), `watchlist_sync.py`, `dashboard.py`, `performance.py`, and `swing_journal.py` expectancy check.
4. Output the **COMPLETE 11-section Weekly v3.1 Portfolio Scorecard & Screener Report** directly in this Antigravity chat response first (separating Verified Data, Estimates, Calculations, Assumptions, Missing Data).
5. TELEGRAM DELIVERY RULE: Do NOT send the full report to Telegram. Send ONLY a **crisp, mobile-friendly Final Decision summary** (<=15 lines: Portfolio Value in USD/IDR & P&L, Core/Swing/Cash %, Final Weekly Decision, top rebalancing/watchlist/deterioration action items, and `Full 11-section report in Antigravity chat`) via `python3 /root/pluang-agent/notify_telegram.py`. NEVER place or cancel orders without explicit user confirmation.
```
