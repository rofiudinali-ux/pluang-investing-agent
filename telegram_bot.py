#!/usr/bin/env python3
"""Two-way Telegram bot for Pluang Portfolio Agent (locked to configured TELEGRAM_CHAT_ID)."""

import os
import queue
import re
import subprocess
import sys
import threading
import time
import shutil
from pathlib import Path

from tg_common import load_env, send_telegram_text, tg_call

CONFIG_DIR = Path.home() / ".config" / "pluang-agent"
WATCHLIST_PATH = CONFIG_DIR / "watchlist.json"
OFFSET_PATH = CONFIG_DIR / "telegram_offset.txt"
WORKSPACE_DIR = Path(__file__).resolve().parent
AGY_BIN = shutil.which("agy") or str(Path.home() / ".local" / "bin" / "agy")
AGY_MODEL_FAST = os.environ.get("AGY_MODEL_FAST", os.environ.get("AGY_MODEL", "gemini-4-hydrogen-medium"))
AGY_MODEL_DEEP = os.environ.get("AGY_MODEL_DEEP", os.environ.get("AGY_MODEL", "gemini-4-neon-medium"))
DEEP_COMMANDS = {"/audit", "/review", "/check"}
GEMINI_MD = WORKSPACE_DIR / "GEMINI.md"

WORK_QUEUE: queue.Queue[tuple[str, str, str, str]] = queue.Queue()
IS_BUSY = threading.Event()


def send_text(token: str, chat_id: str, text: str) -> None:
    send_telegram_text(token, chat_id, text, timeout=20)


def read_watchlist() -> dict:
    import json

    if not WATCHLIST_PATH.exists():
        return {"triggers": []}
    return json.loads(WATCHLIST_PATH.read_text(encoding="utf-8"))


def write_watchlist(data: dict) -> None:
    import json

    WATCHLIST_PATH.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    WATCHLIST_PATH.chmod(0o600)


def handle_local_command(text: str) -> str | None:
    cmd_parts = text.strip().split()
    if not cmd_parts:
        return None
    cmd = cmd_parts[0].lower().split("@")[0]

    if cmd in ("/start", "/help"):
        return (
            "🤖 **Pluang Portfolio Agent (v3.0)**\n\n"
            "📊 **Live Market & Portfolio**\n"
            "• `/portfolio` — holdings, P&L & cash summary\n"
            "• `/audit` — full v3.0 allocation, cap & theme audit\n"
            "• `/orders` — open orders & recent fills\n"
            "• `/price TICKER` — price, 50/200D SMAs & RSI\n"
            "• `/check TICKER` — 11-section v3.0 analysis & decision\n"
            "• `/review` — quarterly thesis & swing expectancy review\n"
            "• *Or send any plain question!*\n\n"
            "⚡ **Instant Local Commands**\n"
            "• `/dashboard` — v3.0 performance, risk & concentration\n"
            "• `/scan` — market-wide US stock & IPO scan (`0` Gemini tokens)\n"
            "• `/alerts` — view active trigger alerts\n"
            "• `/alert TICKER above|below PRICE` — add alert\n"
            "• `/unalert TICKER` — remove alerts for ticker\n"
            "• `/rules` — view GEMINI.md (v3.0) rules\n\n"
            "🔒 *Read-only here: real orders require an itemized quote and explicit confirmation in Antigravity.*"
        )

    if cmd == "/dashboard":
        try:
            res = subprocess.run(
                [sys.executable, str(WORKSPACE_DIR / "dashboard.py")],
                cwd=str(WORKSPACE_DIR),
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
            out = (res.stdout or "").strip()
            return out if out else (res.stderr or "No snapshot available yet.").strip()
        except Exception as err:
            return f"⚠️ Dashboard error: {err}"

    if cmd == "/alerts":
        wl = read_watchlist()
        triggers = wl.get("triggers", [])
        if not triggers:
            return "🔕 No active price triggers.\nAdd one with: `/alert JPM above 326`"
        lines = [
            "🔔 **Active Trigger Alerts**",
            "📌 `manual (preserved)`  •  🤖 `auto (Pre-Market / Weekly)`",
            "",
        ]
        for t in triggers:
            badge = "🤖" if t.get("source") == "auto" else "📌"
            note = f" *({t['note']})*" if t.get("note") else ""
            lines.append(f"{badge} **{t['symbol']}** `{t['condition']} ${t['price']}`{note}")
        return "\n".join(lines)

    if cmd == "/alert":
        if len(cmd_parts) < 4:
            return "Usage: `/alert TICKER above|below PRICE [note]`"
        sym = re.sub(r"[^A-Z0-9.\-]", "", cmd_parts[1].upper())
        cond = cmd_parts[2].lower()
        if cond not in ("above", "below") or not sym:
            return "Usage: `/alert TICKER above|below PRICE [note]`"
        try:
            price = float(cmd_parts[3].replace("$", ""))
            if price <= 0:
                raise ValueError
        except ValueError:
            return "Invalid price. Example: `/alert JPM above 326`"
        note = " ".join(cmd_parts[4:]).strip()
        wl = read_watchlist()
        triggers = [t for t in wl.get("triggers", []) if not (t["symbol"] == sym and t["condition"] == cond)]
        entry = {"symbol": sym, "condition": cond, "price": price, "source": "manual"}
        if note:
            entry["note"] = note
        triggers.append(entry)
        wl["triggers"] = triggers
        write_watchlist(wl)
        return f"📌 Manual alert pinned: **{sym}** `{cond} ${price}`"

    if cmd == "/unalert":
        if len(cmd_parts) < 2:
            return "Usage: `/unalert TICKER`"
        sym = cmd_parts[1].upper()
        wl = read_watchlist()
        before = len(wl.get("triggers", []))
        wl["triggers"] = [t for t in wl.get("triggers", []) if t["symbol"] != sym]
        write_watchlist(wl)
        removed = before - len(wl["triggers"])
        return f"🗑️ Removed `{removed}` alert(s) for **{sym}**."

    if cmd == "/rules":
        if GEMINI_MD.exists():
            return GEMINI_MD.read_text(encoding="utf-8")
        return "GEMINI.md not found."

    return None


def run_async_subprocess(token: str, chat_id: str, args: list[str], intro: str, label: str) -> None:
    """Run a fast local Python helper in a background thread so polling stays non-blocking."""
    send_text(token, chat_id, intro)

    def _job() -> None:
        try:
            res = subprocess.run(args, cwd=str(WORKSPACE_DIR), capture_output=True, text=True, timeout=60, check=False)
            out = (res.stdout or "").strip()
            send_text(token, chat_id, out if out else f"⚠️ {label} error: {(res.stderr or 'no output')[:400]}")
        except Exception as err:
            send_text(token, chat_id, f"⚠️ {label} error: {err}")

    threading.Thread(target=_job, daemon=True).start()


def build_agy_prompt(text: str) -> tuple[str, str]:
    parts = text.strip().split()
    cmd = parts[0].lower().split("@")[0] if parts else ""
    arg = parts[1].upper() if len(parts) > 1 else ""

    guardrail = (
        f"TELEGRAM READ-ONLY QUERY: Follow {GEMINI_MD} (v3.2) and configurable limits in ~/.config/pluang-agent/portfolio_config.json. "
        "NEVER call any *_place_* or *_cancel_* order tools, and NEVER fabricate missing metrics (explicitly separate Verified Data, Estimates, Calculations, Assumptions, Missing Data). "
        "Always run 1 single lightweight Pluang read first before batching calls; if Pluang returns 403/OAuth error, use last snapshot + Yahoo/SEC/IDX in degraded mode. "
        "Be fast: avoid calling us_stocks_get_fundamentals across all holdings in a loop.\n"
        "TELEGRAM MOBILE FORMATTING RULES (CRITICAL — auto-converted from Markdown to Telegram HTML):\n"
        "- Start with a crisp emoji header (e.g., 💼 **Portfolio Snapshot**) and a 1-line bottom-line takeaway.\n"
        "- Use **bold** section headers with blank lines between sections and concise `• ` bullets.\n"
        "- Highlight tickers in **bold** and key figures/statuses in `code` or short readable phrases (no wide markdown tables, no HTML tags, no giant nested parentheses walls).\n"
        "- Skip boilerplate footers (do NOT list gold/mutual-funds/CFD exclusions or empty Rp0 crypto/IDX lines unless specifically asked).\n"
        "- Use clear visual markers (✅, ⚠️, ❌, 🟢, 🔴) and keep the full reply crisp and scannable (under 2800 chars)."
    )

    if cmd in ("/portfolio", "/portofolio"):
        label = "/portfolio"
        task = (
            "Pull live Pluang holdings (portfolio_get_holdings) and US buying power (portfolio_get_buying_power for us_stocks). "
            "Format concisely into 4 short sections: 1) Value & P&L (total portfolio USD/IDR, unrealized P&L), "
            "2) Cash & Buying Power (cash % vs v3.0 flexible regime target, available USD buying power), "
            "3) Top 5 Holdings (**TICKER** — $val | P&L% | weight%), "
            "4) Quick Takeaway (1-2 lines)."
        )
    elif cmd == "/orders":
        label = "/orders"
        task = "Pull Pluang portfolio_get_transaction_history(asset_class='us_stocks') and list any open orders plus the 5 most recent transactions cleanly."
    elif cmd == "/audit":
        label = "/audit"
        task = (
            f"Pull live Pluang portfolio_get_holdings(category='all', limit=50) and portfolio_get_buying_power(asset_class='us_stocks'), and inspect `python3 {WORKSPACE_DIR / 'dashboard.py'} --json` for v3.0 config caps. "
            "Do NOT loop fundamentals on all stocks. "
            f"Audit cleanly vs {GEMINI_MD} (v3.2) with ✅/⚠️/❌ status sections: "
            "Strategic Allocation vs Ranges (Core 70-90%, Swing 5-15%, Cash 3-15%, ETFs disabled, non-forced), Capital-Size Position Tiers & 90-Day Micro Rule (<1.5%), Sector (35%) & Correlated AI/Semi/Cloud/DataCenter Theme (30-35%), Position Caps (>12% Core, >15% Valuation-Aware Trim, >5% Swing, GOOG+GOOGL combined), and Top 1-2 Priorities."
        )
    elif cmd == "/review":
        label = "/review"
        task = (
            f"Run a v3.2 Quarterly Investment & Strategy Review summary: inspect `python3 {WORKSPACE_DIR / 'dashboard.py'} --json`, live Pluang holdings/buying power, and Top-3 holdings earnings/Form 4 status. "
            "Cover fundamentals/thesis health (any 2-quarter deterioration flags), concentration/theme risk, swing expectancy journal readiness (50-100 trade gate), and benchmark data gaps."
        )
    elif cmd == "/price":
        if not arg:
            return "", ""
        label = f"/price {arg}"
        task = f"Check {arg}: pull Pluang us_stocks_get_price, Pluang us_stocks_get_technicals (DAILY 50/200 SMAs & RSI), and Yahoo Finance get_ticker_info. Summarize current/pre-market price, 50/200D SMA status, RSI, and next earnings date."
    elif cmd == "/check":
        if not arg:
            return "", ""
        label = f"/check {arg}"
        task = (
            f"Evaluate {arg} under {GEMINI_MD} (v3.2) using Pluang us_stocks_get_position + us_stocks_get_price + us_stocks_get_fundamentals, Yahoo Finance get_ticker_info (quality/ROIC/margins/FCF/valuation/50-200D SMAs/earnings), and SEC EDGAR Form 4 (analyze_form4_transactions 90d) + get_key_metrics. "
            "Present a compact mobile version of the 11-section v3.2 output (Summary, Business Quality tier, Financial Health, Multi-Method Valuation tier, 5-Yr Bear/Base/Bull + assumptions, Technicals, Earnings/Form 4, Portfolio Impact, Risk-based Position Sizing if Swing, Risks, and Final Decision from STRONG BUY/BUY/ACCUMULATE/HOLD/WATCHLIST/TRIM/SELL — NEVER output STRONG BUY if critical data is missing)."
        )
    else:
        label = "query"
        task = f"User Telegram message: {text}"

    return label, f"{guardrail}\n\nTask: {task}"


def select_model_for_text(text: str) -> str:
    parts = text.strip().split()
    cmd = parts[0].lower().split("@")[0] if parts else ""
    return AGY_MODEL_DEEP if cmd in DEEP_COMMANDS else AGY_MODEL_FAST


def run_agy(token: str, chat_id: str, prompt: str, model: str = AGY_MODEL_FAST) -> str:
    stop_typing = threading.Event()

    def keep_typing() -> None:
        while not stop_typing.is_set():
            try:
                tg_call(token, "sendChatAction", {"chat_id": chat_id, "action": "typing"}, timeout=10)
            except Exception:
                pass
            stop_typing.wait(4.0)

    typer = threading.Thread(target=keep_typing, daemon=True)
    typer.start()
    try:
        env = os.environ.copy()
        env["PATH"] = f"{Path.home() / '.local' / 'bin'}:{Path.home() / '.gemini' / 'antigravity-cli' / 'bin'}:{env.get('PATH', '')}"
        res = subprocess.run(
            [AGY_BIN, "-p", prompt, "--model", model, "--output-format", "text", "--print-timeout", "180s"],
            cwd=str(WORKSPACE_DIR),
            env=env,
            capture_output=True,
            text=True,
            timeout=195,
            check=False,
        )
        out = (res.stdout or "").strip()
        if res.returncode != 0 and not out:
            err = (res.stderr or "").strip()
            return f"⚠️ Command failed (exit {res.returncode}): {err[:500]}"
        return out or "⚠️ Empty response from agent."
    finally:
        stop_typing.set()


def worker_loop(token: str) -> None:
    while True:
        chat_id, label, prompt, model = WORK_QUEUE.get()
        IS_BUSY.set()
        try:
            reply = run_agy(token, chat_id, prompt, model=model)
            send_text(token, chat_id, reply)
        except Exception as err:
            print(f"Worker error on {label}: {err}", file=sys.stderr, flush=True)
            try:
                send_text(token, chat_id, f"⚠️ Error on {label}: {err}")
            except Exception:
                pass
        finally:
            IS_BUSY.clear()
            WORK_QUEUE.task_done()


def process_message(token: str, allowed_chat_id: str, msg: dict) -> None:
    chat = msg.get("chat", {})
    chat_id = str(chat.get("id", ""))
    text = (msg.get("text") or "").strip()
    if not text:
        return

    if chat_id != allowed_chat_id:
        print(f"Ignored unauthorized message from chat_id={chat_id}", file=sys.stderr, flush=True)
        return

    local_reply = handle_local_command(text)
    if local_reply is not None:
        send_text(token, chat_id, local_reply)
        return

    cmd_head = text.strip().split()[0].lower().split("@")[0]
    if cmd_head == "/scan":
        run_async_subprocess(
            token,
            chat_id,
            [sys.executable, str(WORKSPACE_DIR / "market_screener.py"), "--limit", "4"],
            "🔭 Running market-wide US stock & IPO scan (`0` Gemini tokens)...",
            "/scan",
        )
        return

    label, prompt = build_agy_prompt(text)
    if not prompt:
        send_text(token, chat_id, "Usage: /price <TICKER> or /check <TICKER>")
        return

    model = select_model_for_text(text)
    if IS_BUSY.is_set() or not WORK_QUEUE.empty():
        send_text(token, chat_id, f"⏳ Queued {label} behind your active query...")
    else:
        send_text(token, chat_id, f"⏳ Running {label}...")
    WORK_QUEUE.put((chat_id, label, prompt, model))


def load_offset() -> int:
    if OFFSET_PATH.exists():
        try:
            return int(OFFSET_PATH.read_text().strip())
        except ValueError:
            return 0
    return 0


def save_offset(offset: int) -> None:
    OFFSET_PATH.write_text(str(offset))
    OFFSET_PATH.chmod(0o600)


def main() -> int:
    token, allowed_chat_id = load_env()
    try:
        tg_call(
            token,
            "setMyCommands",
            {
                "commands": [
                    {"command": "portfolio", "description": "Live holdings, P&L & buying power"},
                    {"command": "dashboard", "description": "Instant v3.0 performance & risk dashboard"},
                    {"command": "scan", "description": "Market-wide US stock & IPO scan (0 tokens)"},
                    {"command": "audit", "description": "Audit portfolio vs GEMINI.md v3.0"},
                    {"command": "orders", "description": "Open orders & recent fills"},
                    {"command": "price", "description": "Price, 50/200D SMAs & RSI (/price NVDA)"},
                    {"command": "check", "description": "11-section v3.0 analysis (/check NVDA)"},
                    {"command": "review", "description": "Quarterly review & swing expectancy"},
                    {"command": "alerts", "description": "List active trigger alerts"},
                    {"command": "alert", "description": "Add alert (/alert JPM above 326)"},
                    {"command": "unalert", "description": "Remove alerts (/unalert JPM)"},
                    {"command": "rules", "description": "Show GEMINI.md (v3.0) rules"},
                    {"command": "help", "description": "Show all commands"},
                ]
            },
            timeout=15,
        )
    except Exception as e:
        print(f"Warning: setMyCommands failed: {e}", file=sys.stderr, flush=True)

    threading.Thread(target=worker_loop, args=(token,), daemon=True).start()

    offset = load_offset()
    if offset == 0:
        try:
            init_data = tg_call(token, "getUpdates", {"timeout": 0}, timeout=15)
            results = init_data.get("result", [])
            if results:
                offset = results[-1]["update_id"] + 1
                save_offset(offset)
        except Exception as e:
            print(f"Warning: initial getUpdates failed: {e}", file=sys.stderr, flush=True)

    print(f"Telegram bot listening (allowed chat_id={allowed_chat_id}, offset={offset})...", flush=True)

    while True:
        try:
            data = tg_call(token, "getUpdates", {"offset": offset, "timeout": 25}, timeout=35)
            if not data.get("ok"):
                time.sleep(5)
                continue
            for upd in data.get("result", []):
                offset = max(offset, upd["update_id"] + 1)
                save_offset(offset)
                msg = upd.get("message") or upd.get("edited_message")
                if msg:
                    try:
                        process_message(token, allowed_chat_id, msg)
                    except Exception as err:
                        print(f"Error processing message: {err}", file=sys.stderr, flush=True)
                        try:
                            send_text(token, allowed_chat_id, f"⚠️ Error: {err}")
                        except Exception:
                            pass
        except Exception as loop_err:
            print(f"Polling error: {loop_err}", file=sys.stderr, flush=True)
            time.sleep(5)


if __name__ == "__main__":
    raise SystemExit(main())
