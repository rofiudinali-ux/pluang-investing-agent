#!/usr/bin/env python3
"""Portfolio Performance, Risk, Stress-Test & Concentration Dashboard generator (v3.2)."""

import argparse
from datetime import date
import json
from pathlib import Path
from typing import Any

from config_v3 import CONFIG_DIR, load_config
from performance import (
    calculate_cagr,
    calculate_drawdown_and_volatility,
    calculate_time_weighted_return,
    calculate_xirr,
    compare_with_benchmarks,
    compute_return_attribution,
)
from portfolio_engine import (
    analyze_portfolio_allocation,
    compute_correlation_matrix,
    convert_currency,
    decompose_fx_return,
    run_portfolio_stress_tests,
)
from swing_journal import compute_swing_statistics, load_journal

SNAPSHOTS_PATH = CONFIG_DIR / "portfolio_snapshots.json"
CASHFLOWS_PATH = CONFIG_DIR / "cashflows.json"


def _load_json_list(path: Path, key: str) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, dict):
        return list(data.get(key, []))
    if isinstance(data, list):
        return data
    return []


def record_snapshot(
    snapshot: dict[str, Any],
    path: Path = SNAPSHOTS_PATH,
) -> list[dict[str, Any]]:
    """Upsert a dated portfolio valuation snapshot and persist with chmod 600."""
    rows = _load_json_list(path, "snapshots")
    snap_date = str(snapshot["date"])[:10]
    cleaned = [r for r in rows if str(r.get("date", ""))[:10] != snap_date]
    entry = dict(snapshot)
    entry["date"] = snap_date
    cleaned.append(entry)
    cleaned.sort(key=lambda r: r["date"])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"snapshots": cleaned}, indent=2) + "\n", encoding="utf-8")
    path.chmod(0o600)
    return cleaned


def build_dashboard_report(
    holdings: list[dict[str, Any]],
    cash_usd: float,
    usd_to_idr_rate: float,
    cfg: dict[str, Any] | None = None,
    snapshots: list[dict[str, Any]] | None = None,
    cashflows: list[dict[str, Any]] | None = None,
    realized_pnl_usd: float | None = None,
    unrealized_pnl_usd: float | None = None,
    dividend_income_usd: float | None = None,
    trading_costs_usd: float | None = None,
    taxes_usd: float | None = None,
    invested_capital_usd: float | None = None,
    us_benchmark_series: list[tuple[str, float]] | None = None,
    id_benchmark_series: list[tuple[str, float]] | None = None,
    return_series: dict[str, dict[str, float]] | None = None,
    journal_data: dict[str, list[dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    """Assemble full v3.1 performance, allocation, stress tests, stop audit, attribution, and benchmarks."""
    config = cfg or load_config()
    snaps = snapshots if snapshots is not None else _load_json_list(SNAPSHOTS_PATH, "snapshots")
    flows = cashflows if cashflows is not None else _load_json_list(CASHFLOWS_PATH, "cashflows")
    journal = journal_data if journal_data is not None else load_journal()

    alloc = analyze_portfolio_allocation(holdings, cash_usd, config, usd_to_idr_rate=usd_to_idr_rate)
    risk_cfg = config["risk_limits"]
    as_of_iso = snaps[-1]["date"] if snaps else date.today().isoformat()
    swing_stats = compute_swing_statistics(
        journal["closed_trades"],
        journal["open_trades"],
        min_trades_for_scale=int(risk_cfg["min_trades_before_swing_scale"]),
        recommended_max_sample=int(risk_cfg.get("recommended_trades_max", 100)),
        as_of_date=as_of_iso,
    )

    series_usd = [(s["date"], float(s["total_value_usd"])) for s in snaps if s.get("total_value_usd") is not None]
    series_idr = [
        (s["date"], float(s["total_value_idr"]))
        for s in snaps
        if s.get("total_value_idr") is not None
    ]
    twr_inputs = [
        {
            "date": s["date"],
            "value": float(s["total_value_usd"]),
            "net_cashflow": float(s.get("net_cashflow_usd", 0.0)),
        }
        for s in snaps
        if s.get("total_value_usd") is not None
    ]

    twr = calculate_time_weighted_return(twr_inputs)
    dd_vol = calculate_drawdown_and_volatility(series_usd)

    cagr_pct = None
    if len(series_usd) >= 2:
        cagr_dec = calculate_cagr(
            series_usd[0][1],
            series_usd[-1][1],
            date.fromisoformat(series_usd[0][0][:10]),
            date.fromisoformat(series_usd[-1][0][:10]),
        )
        if cagr_dec is not None:
            cagr_pct = round(cagr_dec * 100.0, 2)

    xirr_pct = None
    net_cf_sum = sum(float(c["amount_usd"]) for c in flows) if flows else None
    if flows:
        cf_pairs = [(c["date"], float(c["amount_usd"])) for c in flows]
        terminal_date = series_usd[-1][0] if series_usd else date.today().isoformat()
        cf_pairs.append((terminal_date, alloc["total_portfolio_usd"]))
        xirr_dec = calculate_xirr(cf_pairs)
        if xirr_dec is not None:
            xirr_pct = round(xirr_dec * 100.0, 2)

    fx_effect = None
    if len(series_usd) >= 2 and snaps[0].get("usd_to_idr_rate") and snaps[-1].get("usd_to_idr_rate"):
        start_fx = float(snaps[0]["usd_to_idr_rate"])
        end_fx = float(snaps[-1]["usd_to_idr_rate"])
        if start_fx > 0 and series_usd[0][1] > 0:
            local_ret = ((series_usd[-1][1] / series_usd[0][1]) - 1.0) * 100.0
            fx_ret = ((end_fx / start_fx) - 1.0) * 100.0
            fx_effect = decompose_fx_return(local_ret, fx_ret)

    attribution = compute_return_attribution(
        realized_pnl_usd=realized_pnl_usd,
        unrealized_pnl_usd=unrealized_pnl_usd,
        dividends_usd=dividend_income_usd,
        fees_usd=trading_costs_usd,
        taxes_usd=taxes_usd,
        net_cashflows_usd=net_cf_sum,
        fx_contribution_pct=(fx_effect["fx_contribution_pct"] if fx_effect else None),
    )

    benchmarks = compare_with_benchmarks(
        series_usd,
        us_benchmark_series,
        id_benchmark_series,
        config["benchmarks"]["blended_weights"],
    )

    stress_tests = run_portfolio_stress_tests(holdings, cash_usd, usd_to_idr_rate, config)

    corr_report = compute_correlation_matrix(return_series or {}) if return_series else {
        "matrix": {},
        "high_correlation_pairs": [],
        "insufficient_overlap_pairs": [],
        "caveat": "Historical correlation does not guarantee future diversification.",
    }

    missing_data: list[str] = []
    if len(snaps) < 2:
        missing_data.append("Snapshot history < 2 dates (TWR, CAGR, Drawdown, Volatility pending daily snapshots)")
    if not flows:
        missing_data.append("External deposit/withdrawal cashflow ledger empty (XIRR unavailable)")
    if invested_capital_usd is None:
        missing_data.append("Total historical invested capital unavailable from truncated 20-row Pluang history")
    if realized_pnl_usd is None:
        missing_data.append("Cumulative realized gains/losses unavailable without full historical ledger")
    if dividend_income_usd is None:
        missing_data.append("Cumulative dividend income unavailable without full historical ledger")
    if not return_series:
        missing_data.append("Daily return series not provided for pairwise correlation matrix")
    if alloc["missing_etf_lookthrough"] and config.get("allow_etfs", False):
        missing_data.append(
            f"ETF constituent look-through unconfigured for: {', '.join(alloc['missing_etf_lookthrough'])}"
        )

    total_idr = convert_currency(alloc["total_portfolio_usd"], "USD", "IDR", usd_to_idr_rate)
    return {
        "version": config.get("version", "3.2"),
        "summary": {
            "total_portfolio_usd": alloc["total_portfolio_usd"],
            "total_portfolio_idr": round(total_idr, 0),
            "equity_value_usd": alloc["equity_value_usd"],
            "cash_balance_usd": alloc["cash_usd"],
            "invested_capital_usd": invested_capital_usd,
            "unrealized_pnl_usd": unrealized_pnl_usd,
            "realized_pnl_usd": realized_pnl_usd,
            "dividend_income_usd": dividend_income_usd,
            "trading_costs_usd": trading_costs_usd,
            "taxes_usd": taxes_usd,
            "cagr_pct": cagr_pct,
            "xirr_pct": xirr_pct,
            "twr_pct": twr["twr_pct"],
            "max_drawdown_pct": dd_vol["max_drawdown_pct"],
            "annualized_volatility_pct": dd_vol["annualized_volatility_pct"],
            "snapshot_count": len(snaps),
            "idr_snapshots_count": len(series_idr),
        },
        "fx": {
            "usd_to_idr_rate": usd_to_idr_rate,
            "currency_exposure": alloc["currency_exposure_pct"],
            "fx_return_decomposition": fx_effect,
        },
        "attribution": attribution,
        "allocation_and_concentration": alloc,
        "stress_tests": stress_tests,
        "correlation": corr_report,
        "swing_expectancy": swing_stats,
        "benchmarks": benchmarks,
        "tax_profile": config.get("tax_profile", {}),
        "deposit_routing": config.get("deposit_routing", {}),
        "execution_safety_mode": config.get("execution_safety", {}).get("default_mode", "READ_ONLY"),
        "pluang_structural_notes": [
            "US stocks on Pluang use PALN derivative contracts (PT PG Berjangka -> KBI -> Alpaca): no shareholder voting rights; 15% dividend WHT.",
            "Indonesian stocks (IDX) via Agentic Trading are LIMIT-only, DAY/SESSION validity, in 100-share lots, without SL/TP legs.",
        ],
        "missing_data": missing_data,
    }


def format_dashboard_telegram(report: dict[str, Any]) -> str:
    """Format a compact, mobile-readable Markdown summary for Telegram conversion."""
    s = report["summary"]
    alloc = report["allocation_and_concentration"]
    swing = report["swing_expectancy"]
    tech = alloc["correlated_tech_theme_cluster"]
    st = report["stress_tests"]["scenarios"]

    tier_guide = alloc.get("capital_tier_guidance", {})
    tier_str = (
        f"{alloc['position_count']} vs {tier_guide['min_positions']}-{tier_guide['max_positions']} ({tier_guide['tier_label']})"
        if tier_guide
        else str(alloc["position_count"])
    )
    lines = [
        f"📊 **Portfolio Dashboard (v{report.get('version', '3.2')})**",
        f"• **Total Value:** ${s['total_portfolio_usd']:,.2f} (Rp{s['total_portfolio_idr']:,.0f} @ {report['fx']['usd_to_idr_rate']:,.0f})",
        f"• **Positions:** {tier_str}",
        f"• **Cash:** ${s['cash_balance_usd']:,.2f} ({alloc['allocation_pcts']['cash']}% vs target {alloc['allocation_status']['cash']['target_pct']}%)",
    ]
    if s["unrealized_pnl_usd"] is not None:
        lines.append(f"• **Unrealized P&L:** ${s['unrealized_pnl_usd']:+,.2f}")
    xirr_str = f"{s['xirr_pct']:.2f}%" if s["xirr_pct"] is not None else "N/A"
    twr_str = f"{s['twr_pct']:.2f}%" if s["twr_pct"] is not None else "N/A"
    mdd_str = f"{s['max_drawdown_pct']:.2f}%" if s["max_drawdown_pct"] is not None else "N/A"
    lines.append(f"• **Metrics:** XIRR {xirr_str} (Investor) | TWR {twr_str} (Skill) | MaxDD {mdd_str}")
    lines.extend([
        "",
        "🎯 **Allocation vs Ranges (Non-Forced)**",
        f"• Core: {alloc['allocation_pcts']['core']}% ({alloc['allocation_status']['core']['status']})",
        "• ETF: Disabled (0%)" if alloc["allocation_pcts"]["etf"] == 0 else f"• ETF: {alloc['allocation_pcts']['etf']}%",
        f"• Swing: {alloc['allocation_pcts']['swing']}% ({alloc['allocation_status']['swing']['status']})",
        f"• Cash: {alloc['allocation_pcts']['cash']}% ({alloc['allocation_status']['cash']['status']})",
        "",
        "⚠️ **Concentration & Stress Risk**",
        f"• Top-5 Weight: {alloc['top5_exposure_pct']}% | HHI: {alloc['herfindahl_index']}",
        f"• AI/Semi/Cloud/DC Theme: {tech['combined_effective_pct']}% (Cap {tech['hard_cap_pct']}% {'❌' if tech['exceeds_hard_cap'] else '✅'})",
        f"• Cap Warnings: {len(alloc['threshold_controls']['cap_warnings'])} | Micro (<1.5%): {len(alloc['micro_positions'])}",
        f"• Tech -35% Stress: {st.get('tech_ai_selloff_35', {}).get('usd_impact_pct', 'N/A')}% | Market -20%: {st.get('broad_market_decline_20', {}).get('usd_impact_pct', 'N/A')}%",
        f"• Swing Journal: {swing['completed_trades']} trades | Open Risk: {swing['open_swing_risk_pct']}%",
    ])
    unprotected = [x["symbol"] for x in swing.get("open_stop_audit", []) if not x["stop_protected"]]
    if unprotected:
        lines.append(f"• Stop Audit: {', '.join(unprotected)} relies on watchlist/manual protection (no resting GTC SL)")
    if report["missing_data"]:
        lines.extend(["", "ℹ️ **Pending History / Missing Data**"])
        for item in report["missing_data"][:3]:
            lines.append(f"• {item}")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="Inspect v3.2 Portfolio Dashboard from latest snapshot.")
    parser.add_argument("--json", action="store_true", help="Output raw JSON report.")
    args = parser.parse_args()

    snaps = _load_json_list(SNAPSHOTS_PATH, "snapshots")
    if not snaps:
        print("No snapshots recorded in ~/.config/pluang-agent/portfolio_snapshots.json yet.")
        return 1
    latest = snaps[-1]
    report = build_dashboard_report(
        holdings=latest.get("holdings", []),
        cash_usd=float(latest.get("cash_usd", 0.0)),
        usd_to_idr_rate=float(latest.get("usd_to_idr_rate", 16000.0)),
        unrealized_pnl_usd=latest.get("unrealized_pnl_usd"),
        realized_pnl_usd=latest.get("realized_pnl_usd"),
        dividend_income_usd=latest.get("dividend_income_usd"),
        trading_costs_usd=latest.get("trading_costs_usd"),
        invested_capital_usd=latest.get("invested_capital_usd"),
    )
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(format_dashboard_telegram(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
