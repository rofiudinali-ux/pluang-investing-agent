#!/usr/bin/env python3
"""Swing trading expectancy journal, regime attribution, and Pluang protective-stop audit (v3.1)."""

import json
from pathlib import Path
from typing import Any

JOURNAL_PATH = Path.home() / ".config" / "pluang-agent" / "swing_journal.json"


def load_journal(path: Path = JOURNAL_PATH) -> dict[str, list[dict[str, Any]]]:
    """Load swing trade journal from disk, returning empty structure if absent."""
    if not path.exists():
        return {"open_trades": [], "closed_trades": []}
    data = json.loads(path.read_text(encoding="utf-8"))
    return {
        "open_trades": list(data.get("open_trades", [])),
        "closed_trades": list(data.get("closed_trades", [])),
    }


def save_journal(journal: dict[str, list[dict[str, Any]]], path: Path = JOURNAL_PATH) -> None:
    """Persist swing trade journal with owner-only permissions."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(journal, indent=2) + "\n", encoding="utf-8")
    path.chmod(0o600)


def _trade_net_pnl(trade: dict[str, Any]) -> tuple[float, float]:
    fees = float(trade.get("fees_usd", 0.0)) + float(trade.get("fx_cost_usd", 0.0)) + float(trade.get("slippage_usd", 0.0))
    if "net_pnl_usd" in trade and trade["net_pnl_usd"] is not None:
        return float(trade["net_pnl_usd"]), fees
    gross = (float(trade["exit_price"]) - float(trade["entry_price"])) * float(trade["shares"])
    return gross - fees, fees


def _summarize_trade_group(trades: list[dict[str, Any]]) -> dict[str, Any]:
    wins: list[float] = []
    losses: list[float] = []
    total_costs = 0.0
    equity = 0.0
    peak = 0.0
    max_drawdown_usd = 0.0

    for trade in trades:
        net_pnl, fees = _trade_net_pnl(trade)
        total_costs += fees
        if net_pnl > 0:
            wins.append(net_pnl)
        elif net_pnl < 0:
            losses.append(abs(net_pnl))

        equity += net_pnl
        if equity > peak:
            peak = equity
        dd = peak - equity
        if dd > max_drawdown_usd:
            max_drawdown_usd = dd

    completed = len(trades)
    win_count = len(wins)
    loss_count = len(losses)
    win_rate = (win_count / completed) if completed > 0 else None
    loss_rate = (loss_count / completed) if completed > 0 else None
    avg_win = (sum(wins) / win_count) if win_count > 0 else 0.0
    avg_loss = (sum(losses) / loss_count) if loss_count > 0 else 0.0
    expectancy = ((win_rate * avg_win) - (loss_rate * avg_loss)) if (win_rate is not None and loss_rate is not None) else None

    gross_wins = sum(wins)
    gross_losses = sum(losses)
    profit_factor = None
    if gross_losses > 0:
        profit_factor = round(gross_wins / gross_losses, 3)
    elif gross_wins > 0:
        profit_factor = float("inf")

    return {
        "completed_trades": completed,
        "winning_trades": win_count,
        "losing_trades": loss_count,
        "breakeven_trades": max(0, completed - win_count - loss_count),
        "win_rate_pct": round(win_rate * 100.0, 2) if win_rate is not None else None,
        "avg_win_usd": round(avg_win, 2) if completed > 0 else None,
        "avg_loss_usd": round(avg_loss, 2) if completed > 0 else None,
        "profit_factor": profit_factor,
        "expectancy_usd": round(expectancy, 2) if expectancy is not None else None,
        "net_realized_pnl_usd": round(equity, 2),
        "total_trading_costs_usd": round(total_costs, 2),
        "max_drawdown_usd": round(max_drawdown_usd, 2),
    }


def audit_open_stops(open_trades: list[dict[str, Any]], as_of_date: str | None = None) -> list[dict[str, Any]]:
    """Audit open swing trades for missing/expired broker stops and Pluang GTC/fractional constraints."""
    findings: list[dict[str, Any]] = []
    for t in open_trades:
        sym = str(t.get("symbol", "")).upper().strip()
        shares = float(t.get("shares", 0.0))
        is_frac = abs(shares - round(shares)) > 1e-6
        tif = str(t.get("stop_time_in_force", "WATCHLIST_ONLY")).upper().strip()
        stop_status = str(t.get("broker_stop_status", "UNVERIFIED")).upper().strip()
        stop_exp = str(t.get("stop_expires_on", ""))[:10]
        market = str(t.get("market", "US")).upper().strip()

        issues: list[str] = []
        if stop_status in ("EXPIRED", "CANCELLED", "NONE", "UNVERIFIED"):
            issues.append(f"Broker stop status is {stop_status} — do not assume resting GTC protection")
        if tif in ("GOOD_TILL_MARKET_CLOSE", "DAY", "SESSION") and stop_exp and as_of_date and as_of_date[:10] > stop_exp:
            issues.append(f"Day/session stop expired after {stop_exp}")
        if is_frac and market == "US" and tif == "GOOD_TILL_CANCEL":
            issues.append("Fractional US position cannot hold GOOD_TILL_CANCEL stop on Pluang")
        if market == "IDX" and stop_status == "BROKER_STOP_ACTIVE":
            issues.append("Pluang Agentic IDX orders do not support server-side SL/TP; verify in app")

        findings.append({
            "symbol": sym,
            "shares": shares,
            "is_fractional": is_frac,
            "stop_loss": t.get("stop_loss"),
            "broker_stop_status": stop_status,
            "stop_protected": len(issues) == 0,
            "issues": issues,
        })
    return findings


def compute_swing_statistics(
    closed_trades: list[dict[str, Any]],
    open_trades: list[dict[str, Any]] | None = None,
    min_trades_for_scale: int = 50,
    recommended_max_sample: int = 100,
    as_of_date: str | None = None,
) -> dict[str, Any]:
    """Compute Expectancy, profit factor, regime breakdown, scale-out comparison, and open stop audit."""
    overall = _summarize_trade_group(closed_trades)

    by_regime: dict[str, dict[str, Any]] = {}
    regime_groups: dict[str, list[dict[str, Any]]] = {}
    partial_trades: list[dict[str, Any]] = []
    full_exit_trades: list[dict[str, Any]] = []
    for t in closed_trades:
        reg = str(t.get("market_regime", "unspecified")).lower().strip()
        regime_groups.setdefault(reg, []).append(t)
        if t.get("used_partial_target1_scale_out"):
            partial_trades.append(t)
        else:
            full_exit_trades.append(t)

    for reg, grp in sorted(regime_groups.items()):
        by_regime[reg] = _summarize_trade_group(grp)

    scale_out_comp = {
        "partial_target1_scale_out": _summarize_trade_group(partial_trades) if partial_trades else None,
        "full_position_exit": _summarize_trade_group(full_exit_trades) if full_exit_trades else None,
    }

    open_list = open_trades or []
    open_risk_usd = sum(max(0.0, float(t.get("planned_risk_usd", 0.0))) for t in open_list)
    open_risk_pct = sum(max(0.0, float(t.get("planned_risk_pct", 0.0))) for t in open_list)
    stop_audit = audit_open_stops(open_list, as_of_date=as_of_date)

    completed = overall["completed_trades"]
    expectancy = overall["expectancy_usd"]
    sufficient_sample = completed >= min_trades_for_scale
    can_scale_allocation = bool(sufficient_sample and expectancy is not None and expectancy > 0)

    overall.update({
        "open_trades_count": len(open_list),
        "open_swing_risk_usd": round(open_risk_usd, 2),
        "open_swing_risk_pct": round(open_risk_pct, 3),
        "by_market_regime": by_regime,
        "scale_out_comparison": scale_out_comp,
        "open_stop_audit": stop_audit,
        "scaling_gate": {
            "required_completed_range": [min_trades_for_scale, recommended_max_sample],
            "sample_sufficient": sufficient_sample,
            "positive_after_cost_expectancy": bool(expectancy is not None and expectancy > 0),
            "eligible_to_increase_allocation": can_scale_allocation,
        },
    })
    return overall
