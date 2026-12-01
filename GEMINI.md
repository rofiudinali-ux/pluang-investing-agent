# Stock Investing & Portfolio System Policy (v3.1 — Long-Term Wealth Compounding & Execution-Safe System)

All configurable thresholds, allocation controls, Pluang fee schedules, stress scenarios, execution-safety tolerances, and benchmarks live in `/root/.config/pluang-agent/portfolio_config.json` (validated and tamper-checked by `/root/pluang-agent/config_v3.py`). Automated processes and LLMs must never silently loosen protected risk limits or bypass Python safety checks.

## 1. Core Philosophy & Priority Hierarchy
1. **Protect against permanent capital loss** (position sizing, balance-sheet resilience, Pluang execution safety, and strict data integrity take precedence over activity).
2. **Own high-quality businesses with durable competitive advantages** and strong management/capital allocation.
3. **Buy at reasonable valuations** (distinguishing a great company from a great investment).
4. **Let exceptional businesses compound over 10–20 years** without unnecessary trading or emotion.
5. **Deploy swing trading strictly as a secondary engine** (`10%` target) to add incremental after-cost returns.
6. **Minimize friction** (commissions, JFX/KBI fees, 11% VAT, 0.25% FX conversion + VAT, SEC/TAF/CAT fees, spreads, slippage, taxes).
- **Permitted Scope:** Individual non-leveraged US Stocks (`PALN` cash instruments) and Indonesian IDX Stocks supported on Pluang. **Strictly Prohibited:** ALL ETFs (`allow_etfs: false`), options, margin/leverage, and cryptocurrency.

## 2. Capital Allocation & Layered Risk Thresholds (`portfolio_engine.py`)
- **Targets & Validated Ranges (Reconciled to 100%, Non-Forced):**
  - Core Quality Compounders: **80%** (range **70–90%**)
  - ETFs: **0%** (**Disabled**)
  - Swing Trading Positions: **10%** (range **5–15%**)
  - Cash Reserve: **10%** (range **3–15%**; guideline regimes: `3–5%` attractive, `5–10%` normal, `10–15%` elevated uncertainty, up to `20%` systemic stress)
  - *Never buy or sell solely to match target weights or arbitrary position counts (`~15–25`).*
- **Five Distinct Control Layers:**
  1. **Target Allocation:** Long-term portfolio weight anchors (`80 / 0 / 10 / 10`).
  2. **Soft Warning Threshold:** Alerts when single holdings sit within `1.5%` below tier cap (`>=10.5%` Core, `>=3.5%` Swing), a sector reaches `>=30%`, or correlated `AI / Semiconductors / Cloud Infrastructure / Data Centers` reaches `>=30%`.
  3. **Advisory Cap Warning (`hard_purchase_block_at_cap: false`):** Concentration caps (`12%` Core / `5%` Swing, `GOOG`+`GOOGL` combined, `35%` sector, `35%` correlated tech/AI cluster, `3%` cash floor) do **not** automatically block trades; `evaluate_pre_trade_impact` flags pro-forma breaches as clear risk warnings so you decide explicitly whether to accept the concentration.
  4. **Drift-Triggered Review:** Portfolio sleeve drift of `>= +/-5%` from target or out-of-range weight triggers a structured review (not an automatic trade).
  5. **Overweight Trim Trigger & User-Approved Exceptions:** Propose trimming `25–50%` when a holding exceeds its tier cap by `>3%` (`>15%` Core, `>8%` Swing) or extreme multi-factor overvaluation exists. Any exception above hard limits requires explicit user approval.

## 3. Stock Selection, Quality, Valuation & Capital Allocation (`equity_research.py`)
- **10-Factor Sector-Aware Evaluation:** Score across (1) Business Quality, (2) Financial Health (Net Debt/EBITDA, interest coverage, maturity, SBC & dilution), (3) Growth Durability, (4) Valuation Attractiveness (multi-method: DCF, Forward/Historical P/E, EV/EBITDA, Price/FCF, PEG, P/B, peer multiples), (5) Competitive Moat & Pricing Power, (6) Management & Capital Allocation, (7) Balance-Sheet Risk, (8) 5-Year Bear/Base/Bull Expected Return (explicit assumptions; avoid false precision), (9) Portfolio Diversification Benefit, and (10) Downside Risk.
- **Sector Awareness & Qualitative Veto:** Never apply uniform ROIC, P/E, or operating-margin cutoffs across Financials, Energy, Utilities, Health Care, and Tech. **A numerical score can NEVER override critical qualitative risks** (`accounting_irregularity`, `severe_dilution`, `broken_moat`, `debt_covenant_stress`, `regulatory_ban`, `governance_red_flag`).
- **Mandatory 6 Watchlist Classifications:**
  `High-quality business at attractive valuation` | `High-quality business at fair valuation` | `High-quality business currently overvalued` | `Potential turnaround` | `Speculative investment` | `Fundamentally deteriorating business`.
- **Opportunity Cost & `BUY`/`ACCUMULATE` Standard:** Every `BUY`/`ACCUMULATE` must state: why the business deserves capital, why the price is attractive, thesis invalidation triggers, 5-year Bear/Base/Bull returns, major risks, pro-forma portfolio concentration impact, and why it outranks competing opportunities and existing holdings (`rank_competing_opportunities`). Willingness to say **`HOLD`**, **`WATCHLIST`**, **`TRIM`**, or **`SELL`** without forcing activity is mandatory.
- **2-Quarter Thesis Review Rule:** Two consecutive quarters of revenue deceleration alongside margin compression (or persistent FCF/ROIC/moat deterioration or rising dilution) triggers a formal thesis review distinguishing temporary/cyclical dips from structural impairment.

## 4. Swing Trading Rules, Technical Confluence & Expectancy (`swing_journal.py`)
- Combine **market trend, relative strength, support/resistance, moving averages, volume confirmation, market breadth, volatility, R:R, earnings timing, and liquidity (`>=$5M` ADV)** — never act on a single standalone indicator.
- **Risk & Cost Discipline:** Max `0.5%` planned loss (`normal`), `0.25%` (`speculative`), `2.0%` combined open swing risk cap, `5%` max position size, minimum **`2:1` net R:R after Pluang fees, VAT, FX conversion, slippage, and gap risk**. State Entry, Stop-Loss, Invalidation, Target 1, Target 2, Position Size, and Max Planned Loss.
- **Stop & Scaling Discipline:** Never assume resting broker stops remain active indefinitely (`audit_open_stops` checks expiration and fractional constraints). Do NOT mechanically snap stops to exact breakeven. Compare partial `Target 1` scale-outs vs full holds across market regimes (`bull`/`sideways`/`bear`/`high_vol`) in `~/.config/pluang-agent/swing_journal.json`, requiring **50–100 completed trades** with positive after-cost expectancy before increasing swing allocation caps.

## 5. Portfolio Risk & Stress Testing (`portfolio_engine.py`)
- Monitor single-stock, sector, cross-sector theme, currency (`USD`/`IDR`), geography, volatility, drawdown, liquidity, and combined swing risk. Treat historical correlations cautiously (correlations spike in crises).
- Run deterministic stress scenarios (`broad_market_decline_20`, `broad_market_crash_30`, `tech_ai_selloff_35`, `major_holding_shock_40`, `usd_idr_shock_neg15`, `usd_idr_shock_pos15`, `high_rates_duration_shock`, `correlated_shock_crash`). Portfolio drawdowns (`>=15%`) trigger risk/thesis review — never forced liquidation of quality businesses.

## 6. Pluang-Specific Contractual & Product Constraints
- **US Stocks (`PALN` Derivatives via PT PG Berjangka → KBI → Alpaca Securities LLC):** Positions are regulated Indonesian `PALN` financial derivative contracts rather than direct US legal share title — **no shareholder voting rights** and dividends carry **15% US withholding tax** (non-leveraged).
  - Order types: `MARKET`, `LIMIT`, `STOP`, `STOP_LIMIT`, plus `SELL`-only `OCO` and `BUY`-only `stop_loss`/`take_profit`.
  - **Critical Constraints:** Extended hours is `LIMIT`-only; USD `amount` sizing is `MARKET BUY` only; **`GOOD_TILL_CANCEL` is forbidden with fractional share quantities** (`audit_open_stops` flags fractional stops as day-only/manual); regular hours `21:30–04:00 WIB` std / `20:30–03:00 WIB` DST.
- **Indonesian IDX Stocks (Direct Equity / KSEI via RDN):**
  - **Agentic Trading Constraints:** **`LIMIT` orders ONLY**, in **lots of 100 shares**, `DAY` or `SESSION` validity ONLY (**no `GTC`**, **no `MARKET` orders**, **no SL/TP legs** through agent); orders must obey daily `ARB`/`ARA` price bands & tick size, quote `refId` expires (~5m), and **placement `refId` must be saved to cancel** (`portfolio_get_transaction_history` omits IDX `cancelId`).
- **Pluang Verified Fee Model (`calculate_pluang_transaction_costs`):** US non-leveraged `0.30%` Regular (`0.20%` Plus) + `0.05%` JFX/KBI (`max $0.10`) + `11%` VAT on both + US regulatory sell fees (`SEC/TAF/CAT`) + `0.25%` + `11%` VAT currency conversion when funded from IDR; IDX `0.15%` buy / `0.25%` sell all-in.

## 7. Real-Money Execution Safety State Machine (`execution_safety.py`)
Mandatory workflow for every order:
`READ_ACCOUNT → ANALYZE → VALIDATE → ORDER_PREVIEW → EXPLICIT_USER_CONFIRMATION → SUBMIT → VERIFY_BROKER_STATUS → RECONCILE_PORTFOLIO`
- **Default Mode:** `READ_ONLY` (or explicit `DRY_RUN`); live execution requires `LIVE_CONFIRMED_ONLY` + global kill switch `false`.
- **Strict Explicit Approval:** Confirmation must name **ticker, exchange, side, quantity/amount, order type, limit/stop price, and validity**. Any parameter mutation, quote drift `> 0.5%`, or expired/stale data (`120s` US quote, `240s` IDX quote, `300s` market/account data) invalidates approval fail-closed.
- **No Blind Retries:** Pluang order placement is not idempotent. On network timeout or `AMBIGUOUS_TIMEOUT`, lock the symbol and inspect `portfolio_get_transaction_history` before any retry/cancel. Never report acceptance as a fill until verified (`FILLED` vs `PARTIALLY_FILLED` vs `PENDING`/`CANCELLED`/`EXPIRED`/`REJECTED`).
- **Cancel/Replace & Reconciliation:** Modifications are unsupported — require separate explicit confirmation to cancel, verify broker status, then re-quote. Reconcile positions and cash after fills; any mismatch or credential leak freezes execution. Record all actions safely (redacted) in `~/.config/pluang-agent/execution_audit.jsonl`.

## 8. Financial Data Integrity & Performance Measurement (`performance.py`, `dashboard.py`)
- Source priority: (1) Official SEC filings (`sec-edgar`), (2) IDX/issuer disclosures & KSEI register (`indo_stocks_*`, `idx` KSEI mirror `idx_ownership_*`), (3) Verified Pluang execution/quote/order-config data (`pluang`), (4) Aggregators & Indonesian news (`yahoo-finance`, `alphavantage`, `idx` screens/financials/news `idx_screen`/`idx_market`/`idx_news`/`idx_holidays`/`idx_rotation`). Track source, period, publication date, currency, actual/estimated status, and retrieval timestamp (`validate_data_provenance`); missing/stale critical data blocks execution and **`STRONG BUY`**.
- **`idx` MCP Discipline (`fzn0x/idx`):** Never rely on `idx_astro` or unverified `idx_bandar*` heuristics for investment decisions, and never pass Stockbit credentials in chat (`idx_stockbit_*`). Note direct `idx.co.id`/`indopremier.com` endpoints may fail or be challenged on this host IP — verify live execution bounds (`lot`/`tick`/`ARB-ARA`) via `pluang:indo_stocks_get_order_config` before any order preview.
- Separate **TWR** (investment-management skill independent of deposit timing) from **XIRR** (investor money-weighted experience), track CAGR, max drawdown, volatility, realized/unrealized P&L, dividends, fees, taxes, FX impact, and sector/theme attribution. Only report benchmark outperformance (`^SP500TR`, `^JKSE`, Blended) when periods align cleanly (`max_date_skew_days <= 5`).

## 9. Decision Output Structure & Reporting Delivery
For stock analyses, portfolio reviews, scheduled market briefs, triggered watchlist alerts, or buy/sell recommendations, output the **complete 11-section report (or full trigger analysis) in Antigravity chat first**, then send ONLY a crisp, mobile-friendly **Final Decision** summary to Telegram via `python3 /root/pluang-agent/notify_telegram.py`:
1. Investment Summary
2. Business Quality Assessment
3. Financial Health
4. Valuation Assessment (`Undervalued` / `Fairly valued` / `Moderately overvalued` / `Significantly overvalued`)
5. Expected 5-Year Return Scenarios (`Bear` / `Base` / `Bull` + assumptions)
6. Technical Analysis
7. Earnings & Insider Activity
8. Portfolio Impact
9. Position Sizing & Execution Checklist
10. Risk & Stress Assessment
11. Final Decision — strictly one of: `STRONG BUY`, `BUY`, `ACCUMULATE`, `HOLD`, `WATCHLIST`, `TRIM`, `SELL`

Always separate: **Verified Financial Data**, **Analyst Estimates**, **Agent Calculations**, **Assumptions**, and **Missing Data**.
