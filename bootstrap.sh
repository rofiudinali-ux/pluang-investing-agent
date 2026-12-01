#!/usr/bin/env bash
# Disaster-recovery bootstrap script for Pluang Investing System (v3.1) on Ubuntu/Debian Linux.
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
export PATH="$HOME/.local/bin:$PATH"

RESTORE_STATE=false
SKIP_MCP=false
SKIP_SERVICE=false

for arg in "$@"; do
  case "$arg" in
    --restore-state) RESTORE_STATE=true ;;
    --skip-mcp) SKIP_MCP=true ;;
    --skip-service) SKIP_SERVICE=true ;;
    *) echo "Unknown flag: $arg" >&2; exit 2 ;;
  esac
done

echo "=== 1. Verifying base prerequisites ==="
command -v python3 >/dev/null 2>&1 || { echo "python3 is required"; exit 1; }
command -v curl >/dev/null 2>&1 || { echo "curl is required"; exit 1; }
command -v git >/dev/null 2>&1 || { echo "git is required"; exit 1; }

if ! command -v uv >/dev/null 2>&1; then
  echo "Installing uv..."
  curl -LsSf https://astral.sh/uv/install.sh | sh
  export PATH="$HOME/.local/bin:$PATH"
fi

echo "=== 2. Installing local MCP tools (yfinance-mcp, sec-edgar-mcp, idx) ==="
uv tool install --upgrade yfinance-mcp || uv tool install yfinance-mcp
uv tool install --upgrade sec-edgar-mcp || uv tool install sec-edgar-mcp

if [ ! -x "$HOME/.local/bin/idx" ]; then
  echo "Installing SHA-256 verified fzn0x/idx binary..."
  IDX_INSTALL_DIR="$HOME/.local/bin" curl -fsSL https://raw.githubusercontent.com/fzn0x/idx/main/install.sh | sh
fi
"$HOME/.local/bin/idx" -o json ownership sync >/dev/null || echo "Warning: idx ownership sync skipped/offline"

if [ "$RESTORE_STATE" = true ]; then
  echo "=== 3. Restoring non-secret portfolio state ==="
  python3 "$REPO_DIR/backup_state.py" --restore
fi

echo "=== 4. Initializing config & checking secrets (~/.config/pluang-agent) ==="
mkdir -p "$HOME/.config/pluang-agent"
chmod 700 "$HOME/.config/pluang-agent"
if [ ! -f "$HOME/.config/pluang-agent/portfolio_config.json" ] && [ -f "$REPO_DIR/portfolio_config.example.json" ]; then
  cp "$REPO_DIR/portfolio_config.example.json" "$HOME/.config/pluang-agent/portfolio_config.json"
  chmod 600 "$HOME/.config/pluang-agent/portfolio_config.json"
  echo "Initialized starter ~/.config/pluang-agent/portfolio_config.json from template."
fi
if [ ! -f "$HOME/.config/pluang-agent/telegram.env" ]; then
  if [ -n "${TELEGRAM_BOT_TOKEN:-}" ] && [ -n "${TELEGRAM_CHAT_ID:-}" ]; then
    umask 077
    printf 'TELEGRAM_BOT_TOKEN=%s\nTELEGRAM_CHAT_ID=%s\n' "$TELEGRAM_BOT_TOKEN" "$TELEGRAM_CHAT_ID" > "$HOME/.config/pluang-agent/telegram.env"
    chmod 600 "$HOME/.config/pluang-agent/telegram.env"
    echo "Created telegram.env from environment."
  else
    echo "NOTE: Missing ~/.config/pluang-agent/telegram.env (create with TELEGRAM_BOT_TOKEN & TELEGRAM_CHAT_ID before starting Telegram bot)."
  fi
fi

if [ "$SKIP_MCP" = false ] && command -v agy >/dev/null 2>&1; then
  echo "=== 5. Registering Antigravity MCP servers ==="
  agy mcp add idx "$HOME/.local/bin/idx" mcp || true
  agy mcp add yahoo-finance "$HOME/.local/bin/yfinance-mcp" || true
  if [ -n "${SEC_EDGAR_USER_AGENT:-}" ]; then
    agy mcp add --env "SEC_EDGAR_USER_AGENT=$SEC_EDGAR_USER_AGENT" sec-edgar "$HOME/.local/bin/sec-edgar-mcp" || true
  else
    echo "NOTE: Set SEC_EDGAR_USER_AGENT='YourName email@domain.com' and run: agy mcp add --env SEC_EDGAR_USER_AGENT=... sec-edgar $HOME/.local/bin/sec-edgar-mcp"
  fi
  agy mcp add pluang https://mcp.pluang.com/mcp || true
  if [ -n "${ALPHAVANTAGE_API_KEY:-}" ]; then
    agy mcp add alphavantage "https://mcp.alphavantage.co/mcp?apikey=${ALPHAVANTAGE_API_KEY}" || true
  fi
  echo "Reminder: Authenticate Pluang OAuth on first MCP call in Antigravity."
fi

if [ "$SKIP_SERVICE" = false ] && command -v systemctl >/dev/null 2>&1 && [ "$(id -u)" -eq 0 ]; then
  echo "=== 6. Installing systemd service for Telegram bot ==="
  cp "$REPO_DIR/pluang-telegram-bot.service" /etc/systemd/system/pluang-telegram-bot.service
  systemctl daemon-reload
  systemctl enable pluang-telegram-bot.service
  if [ -f "$HOME/.config/pluang-agent/telegram.env" ]; then
    systemctl restart pluang-telegram-bot.service
  fi
fi

echo "=== 7. Running verification checks ==="
python3 -m py_compile "$REPO_DIR"/*.py "$REPO_DIR"/tests/*.py
python3 -m unittest discover -s "$REPO_DIR/tests" -v

echo "Bootstrap complete! To restore scheduled tasks, open Antigravity in $REPO_DIR and ask it to load GEMINI.md + SCHEDULES.md."
