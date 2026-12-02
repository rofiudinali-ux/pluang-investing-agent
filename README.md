<div align="center">

# 📈 Pluang Agent (v3.2)

**Execution-Safe, Long-Term Wealth Compounding & Multi-Agent Portfolio System**  
*Individual US Stocks (`PALN`) & Indonesian IDX Equities • Strict Real-Money Guardrails • Zero-Token Market Screener • Works Across Every Major AI Agent*

[![Policy v3.2](https://img.shields.io/badge/Policy-v3.2_Long--Term_Compounding-0ea5e9?style=for-the-badge)](./GEMINI.md)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B_(Stdlib_Core)-3776AB?style=for-the-badge&logo=python&logoColor=white)](./config_v3.py)
[![Tests](https://img.shields.io/badge/Tests-36%2F36_Passing-16a34a?style=for-the-badge)](./tests)
[![Execution Mode](https://img.shields.io/badge/Execution-READ__ONLY_Default-dc2626?style=for-the-badge)](./execution_safety.py)
[![Multi-Agent](https://img.shields.io/badge/AI_Agents-Antigravity_%7C_Claude_%7C_Codex_%7C_Cursor-7c3aed?style=for-the-badge)](#multi-agent-setup-guide)

[Features](#-core-capabilities) • [Architecture](#️-system-architecture) • [Quick Start](#-quick-start) • [All AI Agents Setup](#-multi-agent-setup-guide) • [Telegram & Schedules](#-telegram-bot--scheduled-briefs) • [Safety & Privacy](#️-privacy--security-warning)

</div>

---

> [!CAUTION]
> **Privacy Notice Before Sharing or Making Public**  
> If you fork or clone this setup for your own portfolio, **never push `~/.config/pluang-agent/telegram.env`, API tokens, or personal `state_backup/` portfolio snapshots to a public GitHub repository**.  
> `backup_state.py` intentionally backs up portfolio positions, snapshots, and trade logs (`state_backup/`) assuming a **private** backup repository. If you publish or share a copy with friends, keep only `portfolio_config.example.json` and omit `state_backup/`.

---

## 🎯 Why Pluang Agent?

Most LLM trading prompts hallucinate financial numbers, ignore broker fee drag, or run unrestricted order tools. **Pluang Agent v3.2** separates **deterministic math & execution safety** (tested Python engines) from **qualitative research & orchestration** (your AI agent of choice + live MCP data).

| Pillar | What It Enforces |
| :--- | :--- |
| **Compounding First (`80 / 0 / 10 / 10`)** | **80%** Core Quality Compounders (`70–90%`), **0%** ETFs (`allow_etfs: false`), **10%** Swing Engine (`5–15%`), **10%** Cash (`3–15%`), scaled by **capital-size tiers** (`6–10` under `$5k`, `10–16` up to `$25k`, `15–25` above) + **90-day micro-position rule**. |
| **Tax & Broker-Accurate Rules** | Models Indonesian tax asymmetry (`>= 2.5:1` net R:R on US `PALN` swaps vs `>= 2.0:1` on IDX `0.1%` final sell tax), Pluang `PALN` fees/VAT/FX, whole-share preference (`0.25%` fractional cap), and IDX rules (`LIMIT`-only, `100`-share lots, `DAY`/`SESSION`). |
| **Fail-Closed Execution Safety** | `READ_ONLY` by default. Requires `ORDER_PREVIEW` -> `EXPLICIT_USER_CONFIRMATION` (exact ticker, side, qty, price, validity) -> `<= 0.5%` quote drift -> broker fill verification -> post-trade reconciliation + MCP warm-up discipline. |
| **Zero-Token Wide Market Screener** | `market_screener.py` evaluates **2,200+ US stocks** + **~950 IDX stocks** (`idx`) offline/via local Python at **$0 LLM token cost**, flags **2-quarter fundamental deterioration**, and rotates a 100-stock watchlist universe. |
| **Cross-Agent Native** | Ships with **`GEMINI.md`** (Antigravity / Gemini), **`CLAUDE.md`** (Claude Code), and **`AGENTS.md`** (Codex CLI, Cursor, Windsurf, OpenCode, Cline) so any agent enforces identical v3.2 rules. |

---

## 🏗️ System Architecture

```mermaid
flowchart LR
    subgraph MCP["Live Data & Broker MCP Layer"]
        P["Pluang MCP (Live Portfolio, Quotes, PALN & IDX Execution)"]
        I["IDX MCP (fzn0x/idx: KSEI Mirror, ~950 IDX Tickers, News)"]
        S["SEC EDGAR MCP (10-K, 10-Q, 8-K, Form 4, XBRL)"]
        Y["Yahoo Finance MCP (Global Pricing, Estimates, ^SP500TR, ^JKSE)"]
        A["Alpha Vantage MCP Optional (Sentiment, Transcripts, Macro)"]
    end

    subgraph PY["Deterministic Python Engines (Stdlib + Verified Tools)"]
        CFG["config_v3.py (Schema & Tamper Checks)"]
        PE["portfolio_engine.py (Caps, Themes, Pluang Fees, Stress Tests)"]
        ER["equity_research.py (10-Factor Scoring & 2Q Deterioration)"]
        SJ["swing_journal.py (Expectancy Gate & Stop Audits)"]
        SCR["market_screener.py (2,200+ US & IDX Zero-Token Scanner)"]
        PERF["performance.py & dashboard.py (TWR, XIRR, Benchmarks)"]
        SAFE["execution_safety.py (Fail-Closed Order State Machine)"]
    end

    subgraph AGENT["Any AI Agent Client"]
        DOC["GEMINI.md / CLAUDE.md / AGENTS.md"]
        CHAT["11-Section Reports in Chat"]
        TG["Telegram Bot & Alerts (telegram_bot.py / notify_telegram.py)"]
    end

    MCP --> PY
    MCP --> AGENT
    DOC --> AGENT
    PY --> AGENT
    AGENT --> CHAT
    AGENT --> TG
```

### Real-Money Order State Machine (`execution_safety.py`)

```mermaid
sequenceDiagram
    actor User
    participant Agent as AI Agent + execution_safety.py
    participant Pluang as Pluang MCP

    Note over Agent: Default execution_mode = READ_ONLY
    User->>Agent: Request trade idea or order
    Agent->>Pluang: READ_ACCOUNT + Live Quote + IDX Order Config
    Agent->>Agent: VALIDATE (Kill switch false, age <=120s US / <=240s IDX, v3.1 fees & caps)
    Agent-->>User: ORDER_PREVIEW (Exact ticker, exchange, side, qty, order type, price, validity)
    User->>Agent: Explicit confirmation matching preview parameters
    Agent->>Agent: Re-verify quote drift <= 0.5% (fail-closed on mismatch)
    Agent->>Pluang: SUBMIT Order (if network timeout -> lock symbol & block blind retry)
    Pluang-->>Agent: Broker Order Status & Fill Details (save IDX placement refId)
    Agent->>Pluang: RECONCILE_PORTFOLIO (Cash + Holdings) & Audit Log
    Agent-->>User: Verified Fill / Status Summary
```

---

## ⚡ Quick Start

### Prerequisites
- **Linux or macOS** (Ubuntu/Debian/WSL2 recommended; systemd service is Linux-only)
- **Python 3.11+** (`python3`, `git`, `curl`)
- **Node.js / `npx`** *(only needed if your AI client doesn't natively support HTTP+OAuth MCPs and uses `mcp-remote`)*
- A **Pluang account** (for connecting `https://mcp.pluang.com/mcp` via OAuth)

### Step 1: Clone the Repository
```bash
git clone https://github.com/rofiudinali-ux/pluang-investing-agent.git
cd pluang-investing-agent
```

### Step 2: Bootstrap Dependencies & Local Tools
The Python portfolio/risk/performance engines use **zero external pip dependencies** (Python standard library only). The bootstrap script installs `uv`, `yfinance-mcp`, `sec-edgar-mcp`, the SHA-256-verified [`fzn0x/idx`](https://github.com/fzn0x/idx) IDX CLI/MCP + KSEI ownership SQLite mirror, initializes `~/.config/pluang-agent/portfolio_config.json` from [`portfolio_config.example.json`](./portfolio_config.example.json), and runs all unit tests:

```bash
# Option A — Any workstation / Claude Code / Codex / Cursor / Windsurf user:
./bootstrap.sh --skip-mcp --skip-service

# Option B — Full Ubuntu/Debian Antigravity server setup (registers agy MCPs + systemd Telegram bot):
export SEC_EDGAR_USER_AGENT="YourName your@email.com"
export ALPHAVANTAGE_API_KEY="optional_key"
export TELEGRAM_BOT_TOKEN="optional_bot_token"
export TELEGRAM_CHAT_ID="optional_chat_id"
./bootstrap.sh
```

> [!TIP]
> Running as a non-root user on Linux/macOS? `--skip-service` safely skips the `/etc/systemd/system/` installation (only needed if you host the 24/7 Telegram bot daemon on a Linux VPS).

### Step 3: Verify Everything Works Locally
```bash
python3 config_v3.py
python3 -m unittest discover -s tests -v
python3 market_screener.py --limit 5 --deterioration
```
Expected test output: **`Ran 36 tests ... OK`** (zero failures).

### Step 4: Initialize Your Watchlist & Cashflows (Optional Local Files)
Starter config is auto-copied to `~/.config/pluang-agent/portfolio_config.json`. You can review or customize thresholds inside it (`allow_etfs: false`, `core_max_pct: 12.0`, `swing_max_pct: 5.0`, `pluang_tier: "regular"` or `"plus"`, etc.). Watchlist triggers can be auto-generated once holdings/snapshots exist:
```bash
python3 watchlist_sync.py
```

---

## 🤖 Multi-Agent Setup Guide

This repository automatically loads its **v3.2 rules** into almost every modern AI agent:

| AI Agent | Auto-Loaded Rule File | MCP Config Path / CLI | Native HTTP + OAuth (`pluang`) |
| :--- | :--- | :--- | :--- |
| **Antigravity (`agy`)** | [`GEMINI.md`](./GEMINI.md) | `~/.gemini/config/mcp_config.json` (`agy mcp add`) | ✅ Native |
| **Claude Code (`claude`)** | [`CLAUDE.md`](./CLAUDE.md) | `./.mcp.json` or `~/.claude.json` (`claude mcp add`) | ✅ Native |
| **Claude Desktop** | Paste [`GEMINI.md`](./GEMINI.md) in Project | `claude_desktop_config.json` | ⚠️ Use `mcp-remote` or Connectors UI |
| **OpenAI Codex CLI (`codex`)** | [`AGENTS.md`](./AGENTS.md) | `~/.codex/config.toml` | ✅ Native (`experimental_use_rmcp_client = true` / HTTP) |
| **Cursor** | [`AGENTS.md`](./AGENTS.md) | `.cursor/mcp.json` or `~/.cursor/mcp.json` | ✅ Native (or `mcp-remote` fallback) |
| **Windsurf / Cline / OpenCode** | [`AGENTS.md`](./AGENTS.md) | Client `mcp_config.json` / `cline_mcp_settings.json` | ⚠️ Check client; `mcp-remote` always works |

> [!NOTE]
> **SEC EDGAR Compliance:** Replace `"YourName your@email.com"` in `SEC_EDGAR_USER_AGENT` with your real name and email — SEC EDGAR rejects requests without a valid contact header.  
> **Non-Root Paths:** In every config snippet below, replace `YOUR_HOME` (e.g., `/home/alice` on Linux or `/Users/alice` on macOS) with your actual home directory (`echo $HOME`).

<details>
<summary><b>1. Antigravity (<code>agy</code>) — CLI or JSON Setup</b></summary>

```bash
agy mcp add idx "$HOME/.local/bin/idx" mcp
agy mcp add yahoo-finance "$HOME/.local/bin/yfinance-mcp"
agy mcp add --env "SEC_EDGAR_USER_AGENT=YourName your@email.com" sec-edgar "$HOME/.local/bin/sec-edgar-mcp"
agy mcp add pluang https://mcp.pluang.com/mcp
# Optional (news sentiment, transcripts, macro):
agy mcp add alphavantage "https://mcp.alphavantage.co/mcp?apikey=YOUR_KEY"
```

Open `agy` inside the cloned `pluang-investing-agent` folder and say:
> *"Read `GEMINI.md` and run a `READ_ONLY` audit of my Pluang portfolio using `dashboard.py`."*

</details>

<details>
<summary><b>2. Claude Code — One-Line CLI or <code>.mcp.json</code></b></summary>

Run in the repo directory:
```bash
claude mcp add --transport http pluang https://mcp.pluang.com/mcp
claude mcp add idx -- "$HOME/.local/bin/idx" mcp
claude mcp add yahoo-finance -- "$HOME/.local/bin/yfinance-mcp"
claude mcp add sec-edgar -e SEC_EDGAR_USER_AGENT="YourName your@email.com" -- "$HOME/.local/bin/sec-edgar-mcp"
# Optional:
claude mcp add --transport http alphavantage "https://mcp.alphavantage.co/mcp?apikey=YOUR_KEY"
```

Or create a **local untracked** `.mcp.json` (make sure not to commit any personal API keys):
```json
{
  "mcpServers": {
    "pluang": {
      "type": "http",
      "url": "https://mcp.pluang.com/mcp"
    },
    "idx": {
      "command": "YOUR_HOME/.local/bin/idx",
      "args": ["mcp"]
    },
    "yahoo-finance": {
      "command": "YOUR_HOME/.local/bin/yfinance-mcp",
      "args": []
    },
    "sec-edgar": {
      "command": "YOUR_HOME/.local/bin/sec-edgar-mcp",
      "args": [],
      "env": {
        "SEC_EDGAR_USER_AGENT": "YourName your@email.com"
      }
    }
  }
}
```
Start `claude` inside `pluang-investing-agent/` — it automatically loads `CLAUDE.md` -> `GEMINI.md`! Authenticate Pluang OAuth with `/mcp` on first run.

</details>

<details>
<summary><b>3. OpenAI Codex CLI — <code>~/.codex/config.toml</code></b></summary>

Codex automatically reads [`AGENTS.md`](./AGENTS.md). Add the MCP servers to `~/.codex/config.toml`:
```toml
[mcp_servers.pluang]
url = "https://mcp.pluang.com/mcp"

[mcp_servers.idx]
command = "YOUR_HOME/.local/bin/idx"
args = ["mcp"]

[mcp_servers.yahoo-finance]
command = "YOUR_HOME/.local/bin/yfinance-mcp"
args = []

[mcp_servers.sec-edgar]
command = "YOUR_HOME/.local/bin/sec-edgar-mcp"
args = []

[mcp_servers.sec-edgar.env]
SEC_EDGAR_USER_AGENT = "YourName your@email.com"
```
Launch `codex` in the repo directory and authenticate `pluang` OAuth when prompted.

</details>

<details>
<summary><b>4. Cursor / Windsurf / Cline / Claude Desktop — Universal JSON Config</b></summary>

If your client natively supports Streamable HTTP MCP + OAuth (such as newer Cursor builds), use `"url": "https://mcp.pluang.com/mcp"`.  
If your client **only supports local `stdio` MCP servers** (Claude Desktop config file, older IDEs), bridge Pluang via [`mcp-remote`](https://www.npmjs.com/package/mcp-remote) (requires Node.js):

```json
{
  "mcpServers": {
    "pluang": {
      "command": "npx",
      "args": ["-y", "mcp-remote", "https://mcp.pluang.com/mcp"]
    },
    "idx": {
      "command": "YOUR_HOME/.local/bin/idx",
      "args": ["mcp"]
    },
    "yahoo-finance": {
      "command": "YOUR_HOME/.local/bin/yfinance-mcp",
      "args": []
    },
    "sec-edgar": {
      "command": "YOUR_HOME/.local/bin/sec-edgar-mcp",
      "args": [],
      "env": {
        "SEC_EDGAR_USER_AGENT": "YourName your@email.com"
      }
    }
  }
}
```
- **Cursor:** `.cursor/mcp.json` or `~/.cursor/mcp.json` (`AGENTS.md` auto-loaded)
- **Windsurf:** `~/.codeium/windsurf/mcp_config.json` (`AGENTS.md` auto-loaded)
- **Claude Desktop:** `~/Library/Application Support/Claude/claude_desktop_config.json` (macOS) or `~/.config/Claude/claude_desktop_config.json` (Linux) — create a Claude Project and upload/paste `GEMINI.md` as Project Instructions.

</details>

---

## 📱 Telegram Bot & Scheduled Briefs

### Two-Way Mobile Portfolio Assistant (`telegram_bot.py`)
1. Message `@BotFather` on Telegram -> `/newbot` -> copy your bot token.
2. Message `@userinfobot` -> copy your numeric Telegram user/chat ID (bot ignores messages from any other chat ID!).
3. Save secrets with strict `0600` permissions:
   ```bash
   umask 077
   mkdir -p ~/.config/pluang-agent
   cat <<'EOF' > ~/.config/pluang-agent/telegram.env
   TELEGRAM_BOT_TOKEN=123456:your_token_here
   TELEGRAM_CHAT_ID=your_numeric_chat_id
   EOF
   chmod 600 ~/.config/pluang-agent/telegram.env
   ```
4. Test outbound notification:
   ```bash
   python3 notify_telegram.py "✅ Pluang Agent v3.1 connected!"
   ```
5. Supported read-only mobile commands:
   `/portfolio` • `/audit` • `/review` • `/orders` • `/price NVDA` • `/check BBCA` • `/watchlist` • free-form read-only Q&A. *(Order placement/cancellation is permanently blocked via Telegram.)*

### 7 Automated Market Schedules ([`SCHEDULES.md`](./SCHEDULES.md))
| Schedule | Cron (UTC) | Purpose |
| :--- | :--- | :--- |
| **IDX Pre-Market Brief** | `30 1 * * 1-5` | `08:30 WIB` `^JKSE` pulse, `RDN` cash check, `~950` IDX screen, `ARB/ARA` & tick bounds |
| **US Pre-Market Brief #1** | `0 14 * * 1-5` | `21:00 WIB` wide `2,200+` US scan, 2Q deterioration check, watchlist auto-sync |
| **US Trigger Watcher** | `0,30 15-19 * * 1-5` | Regular-hours support/resistance trigger watcher + filled-order alerts (silent when 0 triggers) |
| **US 1-Hour Pre-Close #2** | `0 20 * * 1-5` | Daily snapshot update, open swing stop audit, 5-day earnings blackout warning |
| **Weekly Scorecard** | `0 2 * * 6` | Saturday `09:00 WIB` full US+IDX screener, concentration/HHI, TWR/XIRR benchmark audit |
| **Quarterly Review** | `0 3 1 1,4,7,10 *` | Full 11-section thesis audit, 10-Q/10-K + Form 4 check, swing expectancy review |
| **Annual Strategic Review** | `0 3 2 1 *` | Full-year CAGR, XIRR, TWR, drawdown, FX (`USDIDR=X`), fee/tax drag review |

> **Antigravity one-line restore:** Open `agy` in this repo and run:  
> *"Read `GEMINI.md` and `SCHEDULES.md`, and re-create all 7 `schedule` daemon jobs with `IsDaemon: true` and `ExactTiming: true`."*  
> **Other agents:** Use `notify_telegram.py` + standard Linux/macOS `cron`, GitHub Actions, or OpenAI Codex/Claude scheduled workflows with the exact prompts in [`SCHEDULES.md`](./SCHEDULES.md).

---

## 📊 CLI Preview & Screener Workflow

Run any analysis directly from your terminal (zero LLM tokens required for screening & portfolio telemetry):

```bash
# Portfolio allocation, caps, sector/theme exposure & stress scenarios (JSON or formatted):
python3 dashboard.py

# Zero-token wide US + IDX screener + 2-quarter deterioration scan + rotating 100-stock config sync:
python3 market_screener.py --limit 5 --deterioration --idx --sync-config

# Performance telemetry (TWR vs XIRR, CAGR, max drawdown, USD/IDR FX impact & benchmark skew checks):
python3 performance.py

# Validate & backup non-secret portfolio state to private Git remote:
python3 backup_state.py --push
```

### Sample Multi-Engine Screening Pipeline
1. **Stage 1 (`0` tokens):** Fetches `2,200+` US stocks (`>=$1B` market cap, `>=$5M` ADV, curated quality compounders) and `~950` IDX stocks (`idx -o json stocks screen`), excluding ETFs (`allow_etfs: false`).
2. **Stage 2 (4h cached enrichment):** Scores `10-factor` sector-aware fundamentals + diversification weight against existing portfolio sector weights.
3. **2-Quarter Deterioration Scanner:** Flags currently held names exhibiting 2 consecutive quarters of revenue deceleration + margin/FCF/ROIC stress for formal agent review (`sec-edgar` 10-Q/10-K).
4. **Agent Verification & 11-Section Report:** Your AI agent outputs the structured 11-section analysis in chat (separating **Verified Data**, **Analyst Estimates**, **Agent Calculations**, **Assumptions**, and **Missing Data**) using strictly one verdict: `STRONG BUY` | `BUY` | `ACCUMULATE` | `HOLD` | `WATCHLIST` | `TRIM` | `SELL`.

---

## 📁 Repository Map

| File | Role |
| :--- | :--- |
| [`GEMINI.md`](./GEMINI.md) | Master v3.2 policy & reporting specification (Single Source of Truth) |
| [`AGENTS.md`](./AGENTS.md) / [`CLAUDE.md`](./CLAUDE.md) | Auto-loaded rule shims for Codex CLI, Cursor, Windsurf, Cline & Claude Code |
| [`ARCHITECTURE_V3.md`](./ARCHITECTURE_V3.md) | Module design overview |
| [`config_v3.py`](./config_v3.py) | Config schema validation, tamper checks & rotating screened universe sync |
| [`portfolio_config.example.json`](./portfolio_config.example.json) | Safe starter configuration template (80/0/10/10, caps, Pluang fees, stress shocks) |
| [`portfolio_engine.py`](./portfolio_engine.py) | Allocation sleeves, soft/advisory caps, Pluang US/IDX cost model, sizing, stress tests |
| [`equity_research.py`](./equity_research.py) | 10-factor sector-aware evaluator, qualitative veto flags, 2Q deterioration logic |
| [`execution_safety.py`](./execution_safety.py) | `READ_ONLY` state machine, drift guards, timeout symbol locks, audit logger |
| [`swing_journal.py`](./swing_journal.py) | Swing trade log, regime attribution, 50–100 trade expectancy gate, stop audits |
| [`performance.py`](./performance.py) | TWR, XIRR, CAGR, max drawdown, dividend/fee/FX attribution, aligned benchmarks |
| [`dashboard.py`](./dashboard.py) | Portfolio health & risk audit CLI (`--json` / human summary) |
| [`market_screener.py`](./market_screener.py) | Zero-token 2,200+ US + IDX screener & held-stock deterioration scanner |
| [`watchlist_sync.py`](./watchlist_sync.py) | Auto-sync core/swing/watchlist support levels in `~/.config/pluang-agent/watchlist.json` |
| [`telegram_bot.py`](./telegram_bot.py) / [`notify_telegram.py`](./notify_telegram.py) | Read-only 2-way Telegram assistant & mobile Final Decision notifier |
| [`backup_state.py`](./backup_state.py) / [`bootstrap.sh`](./bootstrap.sh) | Redacted private backup/restore CLI & reproducible environment bootstrapper |
| [`tests/`](./tests) | 36 unit & execution-safety regression tests (`test_v3_system.py`, `test_v31_safety_and_broker.py`) |

---

## 🛡️ Privacy & Security Warning

- **Never enable live trading blindly:** `execution_safety.py` defaults to `READ_ONLY` (`hard_purchase_block_at_cap: false`, `kill_switch_active: false`). Never expose `TELEGRAM_BOT_TOKEN`, Pluang OAuth tokens, or Stockbit credentials in chat or git commits.
- **Sharing With Friends Safely:**
  If this repository contains your personal `state_backup/` folder and you want to share a clean copy publicly:
  1. Keep your personal backup repo **Private**.
  2. Export a clean friend-ready copy without `state_backup/` and git history, or create a clean repo from a tarball omitting `.git/` and `state_backup/`.
- **Not Financial Advice:** This software is an analytical and execution-guardrail framework for personal portfolio discipline. Investing involves risk of capital loss; always verify SEC filings, IDX disclosures, and live Pluang order previews yourself before placing any trade.

---

<div align="center">

Built for disciplined **10–20 year compounding** • Powered by Python stdlib, [`fzn0x/idx`](https://github.com/fzn0x/idx), [`sec-edgar-mcp`](https://github.com/stefanoamorelli/sec-edgar-mcp), [`yfinance-mcp`](https://github.com/Alex2Yang97/yfinance-mcp), and **Pluang MCP**

</div>
