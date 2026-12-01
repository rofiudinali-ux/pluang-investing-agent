#!/usr/bin/env python3
"""Sector-aware equity research, financial provenance, watchlist classification, and opportunity ranking (v3.1)."""

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

VALID_WATCHLIST_CLASSIFICATIONS = (
    "High-quality business at attractive valuation",
    "High-quality business at fair valuation",
    "High-quality business currently overvalued",
    "Potential turnaround",
    "Speculative investment",
    "Fundamentally deteriorating business",
)

SOURCE_PRIORITY = {
    "sec-edgar": 1,
    "idx_disclosure": 2,
    "pluang": 3,
    "yahoo_finance": 4,
    "alphavantage": 5,
}

# Qualitative red flags cap numeric scores and prevent top quality/value tiering
CRITICAL_QUALITATIVE_RISKS = {
    "accounting_irregularity",
    "severe_dilution",
    "broken_moat",
    "debt_covenant_stress",
    "regulatory_ban",
    "governance_red_flag",
}


@dataclass
class FinancialMetricPoint:
    name: str
    value: float | str | None
    source: str  # sec-edgar | idx_disclosure | pluang | yahoo_finance | alphavantage
    reporting_period: str
    publication_date: str
    currency: str
    is_estimate: bool
    retrieved_at: str


def validate_data_provenance(
    points: list[FinancialMetricPoint],
    max_fundamental_age_days: int = 120,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Validate provenance metadata & staleness; fail-closed signal if critical financial inputs are missing or stale."""
    now_dt = now or datetime.now(timezone.utc)
    issues: list[str] = []
    verified: list[dict[str, Any]] = []
    estimates: list[dict[str, Any]] = []
    missing: list[str] = []

    for p in points:
        if p.value is None:
            missing.append(p.name)
            continue
        if p.source not in SOURCE_PRIORITY:
            issues.append(f"{p.name}: unrecognized source '{p.source}'")
        if not p.reporting_period or not p.publication_date or not p.currency or not p.retrieved_at:
            issues.append(f"{p.name}: incomplete provenance metadata (period/date/currency/retrieved_at)")
        else:
            try:
                pub = datetime.fromisoformat(p.publication_date[:10]).replace(tzinfo=timezone.utc)
                age_days = (now_dt - pub).days
                if age_days > max_fundamental_age_days and not p.is_estimate:
                    issues.append(f"{p.name}: fundamental data from {p.publication_date[:10]} is {age_days}d old (> {max_fundamental_age_days}d)")
            except ValueError:
                issues.append(f"{p.name}: invalid publication_date '{p.publication_date}'")

        item = {
            "name": p.name,
            "value": p.value,
            "source": p.source,
            "priority_rank": SOURCE_PRIORITY.get(p.source, 99),
            "period": p.reporting_period,
            "publication_date": p.publication_date,
            "currency": p.currency,
            "retrieved_at": p.retrieved_at,
        }
        if p.is_estimate:
            estimates.append(item)
        else:
            verified.append(item)

    critical_failed = bool(missing or issues)
    return {
        "provenance_complete": not critical_failed,
        "fail_closed_execution_block": critical_failed,
        "verified_data": verified,
        "analyst_estimates": estimates,
        "missing_data": missing,
        "issues": issues,
    }


def _sector_bucket(sector: str) -> str:
    s = (sector or "").lower()
    if any(k in s for k in ("financial", "bank", "insurance")):
        return "financials"
    if any(k in s for k in ("energy", "utility", "utilities", "material", "industrial", "real estate")):
        return "capital_intensive"
    if any(k in s for k in ("health", "consumer")):
        return "defensive_growth"
    return "tech_growth"


def _clamp(v: float, lo: float = 0.0, hi: float = 10.0) -> float:
    return max(lo, min(hi, float(v)))


@dataclass
class StockEvaluationInput:
    symbol: str
    sector: str
    current_price: float
    revenue_growth_3y_pct: float | None = None
    eps_growth_3y_pct: float | None = None
    gross_margin_pct: float | None = None
    operating_margin_pct: float | None = None
    fcf_conversion_pct: float | None = None
    roic_pct: float | None = None
    roe_pct: float | None = None
    net_debt_to_ebitda: float | None = None
    interest_coverage: float | None = None
    share_dilution_yoy_pct: float | None = None
    sbc_pct_of_revenue: float | None = None
    forward_pe: float | None = None
    hist_pe_5y_median: float | None = None
    ev_to_ebitda: float | None = None
    price_to_fcf: float | None = None
    price_to_book: float | None = None
    moat_strength: float = 5.0  # 0-10
    management_capital_allocation: float = 5.0  # 0-10
    growth_durability: float = 5.0  # 0-10
    expected_5y_base_cagr_pct: float | None = None
    downside_resilience: float = 5.0  # 0-10
    diversification_benefit: float = 5.0  # 0-10
    two_quarter_deterioration: bool = False
    is_speculative: bool = False
    qualitative_risk_flags: list[str] = field(default_factory=list)


def score_and_classify_stock(data: StockEvaluationInput) -> dict[str, Any]:
    """Score a stock across the 10 v3.1 criteria using sector-aware metrics and qualitative override rules."""
    bucket = _sector_bucket(data.sector)

    # 1. Business Quality (sector-aware)
    if bucket == "financials":
        eff_score = _clamp((data.roe_pct or 10.0) / 2.0)  # ROE 18% -> 9.0
    elif bucket == "capital_intensive":
        eff_score = _clamp(((data.roic_pct or 10.0) / 1.5) * 0.6 + ((data.fcf_conversion_pct or 70.0) / 20.0))
    else:
        eff_score = _clamp(
            ((data.roic_pct or 12.0) / 2.2) * 0.6
            + ((data.gross_margin_pct or 40.0) / 25.0)
            + ((data.operating_margin_pct or 15.0) / 15.0)
        )

    # 2. Financial Health & Balance-Sheet Risk (sector-aware debt)
    if bucket == "financials":
        health = 7.0
        if data.roe_pct is not None and data.roe_pct < 8.0:
            health -= 2.5
    else:
        nd = data.net_debt_to_ebitda if data.net_debt_to_ebitda is not None else 1.5
        health = 9.0 if nd <= 0.5 else (7.5 if nd <= 2.0 else (5.0 if nd <= 3.5 else 2.5))
        if data.interest_coverage is not None and data.interest_coverage < 3.0:
            health -= 2.5
    if data.share_dilution_yoy_pct is not None and data.share_dilution_yoy_pct > 2.5:
        health -= 1.5
    if data.sbc_pct_of_revenue is not None and data.sbc_pct_of_revenue > 8.0:
        health -= 1.0
    health = _clamp(health)

    # 3. Valuation Attractiveness (multi-method, sector-aware — never universal rigid filter)
    val_signals: list[float] = []
    if bucket == "financials" and data.price_to_book is not None:
        pb = data.price_to_book
        roe = data.roe_pct or 12.0
        # ROE/P/B attractiveness proxy
        ratio = roe / max(0.3, pb * 10.0)
        val_signals.append(_clamp(5.0 * ratio))
    if data.forward_pe is not None and data.forward_pe > 0:
        if data.hist_pe_5y_median and data.hist_pe_5y_median > 0:
            rel = data.hist_pe_5y_median / data.forward_pe
            val_signals.append(_clamp(6.0 * rel))
        else:
            val_signals.append(_clamp(10.0 - max(0.0, data.forward_pe - 14.0) * 0.25))
    if bucket != "financials" and data.ev_to_ebitda is not None and data.ev_to_ebitda > 0:
        val_signals.append(_clamp(10.0 - max(0.0, data.ev_to_ebitda - 10.0) * 0.35))
    if data.price_to_fcf is not None and data.price_to_fcf > 0:
        val_signals.append(_clamp(10.0 - max(0.0, data.price_to_fcf - 15.0) * 0.22))
    valuation_score = round(sum(val_signals) / len(val_signals), 2) if val_signals else 4.0

    # Valuation classification
    if valuation_score >= 7.2:
        val_tier = "Undervalued"
    elif valuation_score >= 5.4:
        val_tier = "Fairly valued"
    elif valuation_score >= 3.8:
        val_tier = "Moderately overvalued"
    else:
        val_tier = "Significantly overvalued"

    # 10-Dimension Composite Score
    dimensions = {
        "business_quality": round(eff_score, 2),
        "financial_health": round(health, 2),
        "growth_durability": round(_clamp(data.growth_durability), 2),
        "valuation_attractiveness": valuation_score,
        "competitive_advantage": round(_clamp(data.moat_strength), 2),
        "management_capital_allocation": round(_clamp(data.management_capital_allocation), 2),
        "balance_sheet_safety": round(health, 2),
        "expected_5y_return": round(_clamp((data.expected_5y_base_cagr_pct or 9.0) / 1.8), 2),
        "portfolio_diversification": round(_clamp(data.diversification_benefit), 2),
        "downside_resilience": round(_clamp(data.downside_resilience), 2),
    }

    raw_composite = round(sum(dimensions.values()) / len(dimensions), 2)

    # Qualitative Risk Override: NEVER let numerical score mask critical qualitative risks
    active_red_flags = [f for f in data.qualitative_risk_flags if f in CRITICAL_QUALITATIVE_RISKS]
    override_applied = bool(active_red_flags)
    final_score = min(raw_composite, 3.9) if override_applied else raw_composite

    # Assign strict Watchlist Classification
    quality_avg = (dimensions["business_quality"] + dimensions["competitive_advantage"] + dimensions["financial_health"]) / 3.0
    if override_applied or data.two_quarter_deterioration:
        watchlist_class = "Fundamentally deteriorating business"
    elif data.is_speculative:
        watchlist_class = "Speculative investment"
    elif quality_avg >= 6.8 and val_tier == "Undervalued":
        watchlist_class = "High-quality business at attractive valuation"
    elif quality_avg >= 6.8 and val_tier == "Fairly valued":
        watchlist_class = "High-quality business at fair valuation"
    elif quality_avg >= 6.8:
        watchlist_class = "High-quality business currently overvalued"
    else:
        watchlist_class = "Potential turnaround"

    return {
        "symbol": data.symbol.upper().strip(),
        "sector_bucket": bucket,
        "dimensions": dimensions,
        "raw_composite_score": raw_composite,
        "final_score": final_score,
        "qualitative_override_applied": override_applied,
        "critical_qualitative_flags": active_red_flags,
        "valuation_classification": val_tier,
        "watchlist_classification": watchlist_class,
        "thesis_review_required": data.two_quarter_deterioration or override_applied,
    }


def estimate_five_year_scenarios(
    current_price: float,
    bear_cagr_pct: float,
    base_cagr_pct: float,
    bull_cagr_pct: float,
    assumptions: dict[str, str],
) -> dict[str, Any]:
    """Compute transparent 5-year Bear/Base/Bull return scenarios without claiming precision guarantees."""
    if current_price <= 0:
        raise ValueError("current_price must be positive")
    if not (bear_cagr_pct <= base_cagr_pct <= bull_cagr_pct):
        raise ValueError("Scenario CAGRs must satisfy Bear <= Base <= Bull")
    out: dict[str, Any] = {
        "horizon_years": 5,
        "guaranteed": False,
        "assumptions": dict(assumptions),
    }
    for name, cagr in (("bear", bear_cagr_pct), ("base", base_cagr_pct), ("bull", bull_cagr_pct)):
        mult = (1.0 + cagr / 100.0) ** 5
        out[name] = {
            "annualized_cagr_pct": round(cagr, 2),
            "five_year_cumulative_pct": round((mult - 1.0) * 100.0, 1),
            "illustrative_value_per_share": round(current_price * mult, 2),
        }
    return out


def rank_competing_opportunities(
    candidates: list[dict[str, Any]],
    existing_holdings_scores: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Compare new buy/accumulate candidates against existing holdings on risk-adjusted score & expected return."""
    ranked_new = sorted(
        candidates,
        key=lambda c: (
            c.get("qualitative_override_applied", False),
            -(float(c.get("final_score", 0.0))),
            -(float(c.get("expected_5y_base_cagr_pct", 0.0))),
        ),
    )
    ranked_existing = sorted(
        existing_holdings_scores or [],
        key=lambda h: (-float(h.get("final_score", 0.0)), -float(h.get("expected_5y_base_cagr_pct", 0.0))),
    )
    best_new = ranked_new[0] if ranked_new else None
    best_existing = ranked_existing[0] if ranked_existing else None

    beats_existing_benchmark = True
    comparison_note = "No existing holding baseline scores supplied for hurdle comparison."
    if best_new and best_existing:
        diff = float(best_new.get("final_score", 0.0)) - float(best_existing.get("final_score", 0.0))
        beats_existing_benchmark = diff >= 0.0 or float(best_new.get("diversification_benefit", 5.0)) >= 7.0
        comparison_note = (
            f"Top new candidate {best_new['symbol']} ({best_new.get('final_score')}/10) vs best existing "
            f"{best_existing['symbol']} ({best_existing.get('final_score')}/10, diff {diff:+.2f})."
        )

    return {
        "ranked_candidates": ranked_new,
        "ranked_existing_holdings": ranked_existing,
        "best_candidate": best_new,
        "beats_or_diversifies_existing": beats_existing_benchmark,
        "capital_allocation_comparison": comparison_note,
    }


def evaluate_holding_deterioration(
    symbol: str,
    quarterly_financials: list[dict[str, Any]],
    info: dict[str, Any] | None = None,
    sector: str = "",
) -> dict[str, Any]:
    """Evaluate the v3.1 2-Quarter thesis deterioration rule on chronological newest-first quarters.

    Each item in ``quarterly_financials`` may include ``period``, ``revenue``,
    ``operating_income``, ``gross_profit``, ``free_cashflow``, and ``shares``.
    Missing fields stay flagged transparently as missing data rather than interpolated.
    """
    sym = symbol.upper().strip()
    info = info or {}
    sec = sector or str(info.get("sector") or "")
    sec_bucket = _sector_bucket(sec)

    quarters = list(quarterly_financials or [])
    warnings: list[str] = []
    missing: list[str] = []

    def _ratio(num: Any, den: Any) -> float | None:
        if num is None or den is None or float(den) == 0.0:
            return None
        return (float(num) / float(den)) * 100.0

    # Extract operating margins (or fallback gross margins) across up to 3 latest quarters (q0 = newest)
    op_margins: list[float] = []
    gross_margins: list[float] = []
    revenues: list[float] = []
    fcfs: list[float] = []
    shares_hist: list[float] = []

    for q in quarters:
        rev = q.get("revenue")
        op = q.get("operating_income")
        gp = q.get("gross_profit")
        fcf = q.get("free_cashflow")
        sh = q.get("shares")
        if rev is not None:
            revenues.append(float(rev))
        om = _ratio(op, rev)
        if om is not None:
            op_margins.append(om)
        gm = _ratio(gp, rev)
        if gm is not None:
            gross_margins.append(gm)
        if fcf is not None:
            fcfs.append(float(fcf))
        if sh is not None and float(sh) > 0:
            shares_hist.append(float(sh))

    # 1. Revenue deceleration check: prefer YoY (q0 vs q4, q1 vs q5); fallback sequential QoQ if <6 quarters
    rev_growth_basis = "none"
    rev_rates: list[float] = []
    if len(revenues) >= 6:
        rev_growth_basis = "YoY"
        for i in range(2):
            if revenues[i + 4] > 0:
                rev_rates.append(((revenues[i] / revenues[i + 4]) - 1.0) * 100.0)
            if i == 1 and len(revenues) >= 7 and revenues[6] > 0:
                rev_rates.append(((revenues[2] / revenues[6]) - 1.0) * 100.0)
    elif len(revenues) >= 5 and revenues[4] > 0 and revenues[3] > 0:
        rev_growth_basis = "YoY_partial"
        rev_rates.append(((revenues[0] / revenues[4]) - 1.0) * 100.0)
        if len(revenues) >= 6 and revenues[5] > 0:
            rev_rates.append(((revenues[1] / revenues[5]) - 1.0) * 100.0)
    elif len(revenues) >= 4:
        rev_growth_basis = "QoQ_fallback"
        for i in range(3):
            if revenues[i + 1] > 0:
                rev_rates.append(((revenues[i] / revenues[i + 1]) - 1.0) * 100.0)

    two_q_rev_decel = False
    if len(rev_rates) >= 3:
        two_q_rev_decel = rev_rates[0] < rev_rates[1] < rev_rates[2]
    elif len(rev_rates) == 2 and rev_rates[0] < rev_rates[1] and rev_rates[0] < 0:
        two_q_rev_decel = True

    # 2. Margin compression across 2 consecutive transitions (op margin first, fallback gross margin)
    margins_used = op_margins if len(op_margins) >= 3 else gross_margins
    two_q_margin_comp = False
    if len(margins_used) >= 3:
        # Compress by at least 0.5pp total and declining in both consecutive quarters
        two_q_margin_comp = (
            margins_used[0] < margins_used[1] < margins_used[2]
            and (margins_used[2] - margins_used[0]) >= 0.5
        )
    elif sec_bucket != "financials":
        missing.append("3+ quarters operating/gross margins")

    if two_q_rev_decel and two_q_margin_comp:
        warnings.append(
            f"2Q deterioration ({rev_growth_basis} rev decel {rev_rates[0]:+.1f}% vs {rev_rates[1]:+.1f}% + margin compression)"
        )
    elif two_q_margin_comp:
        warnings.append(
            f"2Q consecutive margin compression ({margins_used[2]:.1f}% -> {margins_used[1]:.1f}% -> {margins_used[0]:.1f}%)"
        )

    # 3. Free cash flow deterioration (2 negative quarters or TTM FCF <= 0)
    if len(fcfs) >= 2 and fcfs[0] < 0 and fcfs[1] < 0:
        warnings.append("2 consecutive negative quarterly Free Cash Flow")
    elif info.get("freeCashflow") is not None and float(info["freeCashflow"]) < 0:
        warnings.append("Negative TTM Free Cash Flow")
    elif not fcfs and info.get("freeCashflow") is None and sec_bucket != "financials":
        missing.append("Free cash flow")

    # 4. Share dilution (>2% YoY)
    dilution_pct = None
    if len(shares_hist) >= 5 and shares_hist[4] > 0:
        dilution_pct = round(((shares_hist[0] / shares_hist[4]) - 1.0) * 100.0, 2)
        if dilution_pct > 2.0:
            warnings.append(f"Share dilution +{dilution_pct:.1f}% YoY (>2% threshold)")

    # 5. Balance-sheet leverage & ROE decay
    net_debt_ebitda = None
    if sec_bucket != "financials":
        td = info.get("totalDebt")
        tc = info.get("totalCash")
        eb = info.get("ebitda")
        if td is not None and tc is not None and eb and float(eb) > 0:
            net_debt_ebitda = round((float(td) - float(tc)) / float(eb), 2)
            if net_debt_ebitda > 4.0:
                warnings.append(f"Elevated leverage (Net Debt/EBITDA {net_debt_ebitda:.2f}x > 4.0x)")

    roe_pct = round(float(info["returnOnEquity"]) * 100.0, 2) if info.get("returnOnEquity") is not None else None
    if roe_pct is not None and roe_pct < 0.0:
        warnings.append(f"Negative ROE ({roe_pct:.1f}%)")

    # 6. Price below 200D SMA trend breakdown context
    price = info.get("currentPrice") or info.get("regularMarketPrice")
    sma200 = info.get("twoHundredDayAverage")
    dist_200d_pct = None
    if price and sma200 and float(sma200) > 0:
        dist_200d_pct = round(((float(price) / float(sma200)) - 1.0) * 100.0, 2)

    two_q_triggered = (two_q_rev_decel and two_q_margin_comp) or (
        len(fcfs) >= 2 and fcfs[0] < 0 and fcfs[1] < 0
    )
    if two_q_triggered or len(warnings) >= 2:
        status = "THESIS_REVIEW_REQUIRED"
    elif len(warnings) == 1:
        status = "WATCH"
    else:
        status = "OK"

    return {
        "symbol": sym,
        "sector": sec or "Unknown",
        "status": status,
        "two_quarter_rule_triggered": two_q_triggered,
        "rev_growth_basis": rev_growth_basis,
        "latest_rev_growth_pct": round(rev_rates[0], 2) if rev_rates else None,
        "latest_margin_pct": round(margins_used[0], 2) if margins_used else None,
        "roe_pct": roe_pct,
        "net_debt_to_ebitda": net_debt_ebitda,
        "dilution_yoy_pct": dilution_pct,
        "dist_200d_pct": dist_200d_pct,
        "warnings": warnings,
        "missing_data": missing,
    }
