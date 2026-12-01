# CLAUDE.md — Claude Code Instructions (v3.1)

@./GEMINI.md

When running inside **Claude Code** or any Claude MCP workspace, follow all rules in [GEMINI.md](./GEMINI.md) and [AGENTS.md](./AGENTS.md):

1. Read `~/.config/pluang-agent/portfolio_config.json` (or copy `portfolio_config.example.json` if uninitialized) before performing portfolio or stock evaluations.
2. **Never execute real-money Pluang orders** (`*_place_*` / `*_cancel_*`) without passing `execution_safety.py` checks (`READ_ONLY -> ORDER_PREVIEW -> EXPLICIT_USER_CONFIRMATION -> SUBMIT -> VERIFY_BROKER_STATUS -> RECONCILE_PORTFOLIO`) and receiving explicit confirmation of ticker, exchange, side, quantity/amount, order type, price, and validity.
3. Run deterministic Python checks (`python3 dashboard.py --json`, `python3 market_screener.py --limit 5 --deterioration`, `python3 performance.py`, `python3 -m unittest discover -s tests -v`) rather than estimating portfolio weights, Pluang VAT/JFX/FX fees, or swing R:R mentally.
4. For stock analyses or portfolio reviews, output the full **11-section report** in chat first (strictly separating **Verified Financial Data**, **Analyst Estimates**, **Agent Calculations**, **Assumptions**, and **Missing Data**), and send only a crisp `Final Decision` summary to Telegram via `python3 notify_telegram.py` if Telegram is configured.
5. Configure MCP servers for Claude Code via `.mcp.json` or `claude mcp add` as documented in [README.md](./README.md#claude-code).
