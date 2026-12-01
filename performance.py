#!/usr/bin/env python3
"""Portfolio performance, XIRR, TWR, drawdown, volatility, attribution, and aligned benchmark engine (v3.1)."""

from datetime import date, timedelta
import math
from typing import Any


def parse_iso_date(value: str | date) -> date:
    """Parse YYYY-MM-DD (or ISO timestamp prefix) into a date object."""
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value)[:10])


def calculate_cagr(start_value: float, end_value: float, start_date: date, end_date: date) -> float | None:
    """Calculate annualized CAGR as decimal return (e.g. 0.12 for 12%), or None if invalid."""
    days = (end_date - start_date).days
    if days <= 0 or start_value <= 0 or end_value <= 0:
        return None
    years = days / 365.25
    return (end_value / start_value) ** (1.0 / years) - 1.0


def calculate_xirr(cashflows: list[tuple[date | str, float]]) -> float | None:
    """Compute XIRR (money-weighted investor experience return) via Newton-Raphson + bisection fallback."""
    if len(cashflows) < 2:
        return None
    parsed = sorted((parse_iso_date(d), float(amt)) for d, amt in cashflows)
    amounts = [a for _, a in parsed]
    if not (any(a > 0 for a in amounts) and any(a < 0 for a in amounts)):
        return None
    t0 = parsed[0][0]
    t_end = parsed[-1][0]
    if (t_end - t0).days <= 0:
        return None

    times = [(d - t0).days / 365.0 for d, _ in parsed]

    def npv(rate: float) -> float:
        base = 1.0 + rate
        if base <= 0:
            return float("inf")
        return sum(a / (base ** t) for t, a in zip(times, amounts))

    def d_npv(rate: float) -> float:
        base = 1.0 + rate
        if base <= 0:
            return float("nan")
        return sum(-t * a / (base ** (t + 1.0)) for t, a in zip(times, amounts))

    rate = 0.10
    for _ in range(50):
        val = npv(rate)
        deriv = d_npv(rate)
        if abs(val) < 1e-8:
            return rate
        if not deriv or math.isnan(deriv):
            break
        nxt = rate - val / deriv
        if nxt <= -0.9999 or nxt > 500.0:
            break
        if abs(nxt - rate) < 1e-10:
            return nxt
        rate = nxt

    lo, hi = -0.999, 100.0
    f_lo, f_hi = npv(lo), npv(hi)
    if math.isnan(f_lo) or math.isnan(f_hi) or f_lo * f_hi > 0:
        return None
    for _ in range(120):
        mid = 0.5 * (lo + hi)
        f_mid = npv(mid)
        if abs(f_mid) < 1e-8 or (hi - lo) < 1e-10:
            return mid
        if f_lo * f_mid <= 0:
            hi, f_hi = mid, f_mid
        else:
            lo, f_lo = mid, f_mid
    return 0.5 * (lo + hi)


def calculate_time_weighted_return(snapshots: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute chained Time-Weighted Return (TWR — investment-management skill metric)."""
    if len(snapshots) < 2:
        return {"twr_pct": None, "reason": "At least 2 dated valuation snapshots required for TWR"}

    ordered = sorted(snapshots, key=lambda s: parse_iso_date(s["date"]))
    cumulative = 1.0
    subperiod_returns: list[float] = []
    valid_periods = 0

    for idx in range(1, len(ordered)):
        prev_val = float(ordered[idx - 1]["value"])
        cur_val = float(ordered[idx]["value"])
        cf = float(ordered[idx].get("net_cashflow", 0.0))
        if prev_val <= 0:
            return {"twr_pct": None, "reason": "Non-positive starting valuation encountered in snapshot series"}
        r_sub = ((cur_val - cf) / prev_val) - 1.0
        subperiod_returns.append(r_sub)
        cumulative *= (1.0 + r_sub)
        valid_periods += 1

    return {
        "twr_pct": round((cumulative - 1.0) * 100.0, 4),
        "periods": valid_periods,
        "subperiod_returns": subperiod_returns,
        "start_date": str(ordered[0]["date"])[:10],
        "end_date": str(ordered[-1]["date"])[:10],
    }


def calculate_drawdown_and_volatility(
    series: list[tuple[date | str, float]],
    periods_per_year: float = 252.0,
) -> dict[str, Any]:
    """Compute maximum drawdown (%) and annualized volatility (%) from a valuation series."""
    if len(series) < 2:
        return {
            "max_drawdown_pct": None,
            "annualized_volatility_pct": None,
            "reason": "Insufficient valuation points for drawdown/volatility",
        }
    ordered = sorted((parse_iso_date(d), float(v)) for d, v in series)
    values = [v for _, v in ordered]
    peak = values[0]
    max_dd = 0.0
    for v in values:
        if v > peak:
            peak = v
        if peak > 0:
            dd = (peak - v) / peak
            if dd > max_dd:
                max_dd = dd

    rets: list[float] = []
    for i in range(1, len(values)):
        if values[i - 1] > 0:
            rets.append((values[i] / values[i - 1]) - 1.0)

    ann_vol = None
    if len(rets) >= 2:
        mean_r = sum(rets) / len(rets)
        var = sum((r - mean_r) ** 2 for r in rets) / (len(rets) - 1)
        ann_vol = round(math.sqrt(var) * math.sqrt(periods_per_year) * 100.0, 2)

    return {
        "max_drawdown_pct": round(max_dd * 100.0, 2),
        "annualized_volatility_pct": ann_vol,
        "observations": len(ordered),
    }


def _nearest_point_on_or_before(
    series: list[tuple[date, float]],
    target: date,
    max_gap_days: int = 10,
) -> tuple[date, float] | None:
    """Return latest observation on or before target within max_gap_days."""
    candidates = [pt for pt in series if pt[0] <= target]
    if not candidates:
        return None
    best = candidates[-1]
    if (target - best[0]).days > max_gap_days:
        return None
    return best


def compute_horizon_return(
    series: list[tuple[date | str, float]],
    as_of: date,
    horizon: str,
) -> dict[str, Any]:
    """Compute return (%) over 1M, 3M, YTD, 1Y, 3Y, or 5Y horizons."""
    if not series:
        return {"return_pct": None, "annualized_pct": None, "complete": False, "reason": "No series data"}
    ordered = sorted((parse_iso_date(d), float(v)) for d, v in series)
    end_pt = ordered[-1]

    horizon_map = {
        "1M": as_of - timedelta(days=30),
        "3M": as_of - timedelta(days=91),
        "YTD": date(as_of.year, 1, 1) - timedelta(days=1),
        "1Y": date(as_of.year - 1, as_of.month, min(as_of.day, 28)),
        "3Y": date(as_of.year - 3, as_of.month, min(as_of.day, 28)),
        "5Y": date(as_of.year - 5, as_of.month, min(as_of.day, 28)),
    }
    if horizon not in horizon_map:
        raise ValueError(f"Unsupported horizon '{horizon}'")

    start_target = horizon_map[horizon]
    start_pt = _nearest_point_on_or_before(ordered, start_target, max_gap_days=14)
    if start_pt is None or start_pt[1] <= 0 or end_pt[0] <= start_pt[0]:
        return {
            "return_pct": None,
            "annualized_pct": None,
            "complete": False,
            "reason": f"Missing history back to {start_target.isoformat()}",
        }

    total_ret = ((end_pt[1] / start_pt[1]) - 1.0) * 100.0
    ann_ret = None
    if horizon in ("3Y", "5Y"):
        cagr = calculate_cagr(start_pt[1], end_pt[1], start_pt[0], end_pt[0])
        ann_ret = round(cagr * 100.0, 2) if cagr is not None else None

    return {
        "return_pct": round(total_ret, 2),
        "annualized_pct": ann_ret,
        "start_date": start_pt[0].isoformat(),
        "end_date": end_pt[0].isoformat(),
        "complete": True,
    }


def _dates_aligned(a: dict[str, Any], b: dict[str, Any], max_skew_days: int = 5) -> bool:
    if not (a.get("complete") and b.get("complete")):
        return False
    s1 = parse_iso_date(a["start_date"])
    s2 = parse_iso_date(b["start_date"])
    e1 = parse_iso_date(a["end_date"])
    e2 = parse_iso_date(b["end_date"])
    return abs((s1 - s2).days) <= max_skew_days and abs((e1 - e2).days) <= max_skew_days


def compare_with_benchmarks(
    portfolio_series: list[tuple[date | str, float]],
    us_benchmark_series: list[tuple[date | str, float]] | None,
    id_benchmark_series: list[tuple[date | str, float]] | None,
    blended_weights: dict[str, float],
    as_of: date | None = None,
    cash_annual_return_pct: float = 0.0,
    max_date_skew_days: int = 5,
) -> dict[str, Any]:
    """Compare portfolio vs S&P 500 TR, IDX Composite, and blended benchmark with period-alignment validation."""
    ref_date = as_of or (parse_iso_date(portfolio_series[-1][0]) if portfolio_series else date.today())
    horizons = ("1M", "3M", "YTD", "1Y", "3Y", "5Y")
    w_us = float(blended_weights.get("us_equities", 0.0))
    w_id = float(blended_weights.get("id_equities", 0.0))
    w_cash = float(blended_weights.get("cash", 0.0))

    comparison: dict[str, Any] = {}
    for h in horizons:
        port_res = compute_horizon_return(portfolio_series, ref_date, h)
        us_res = compute_horizon_return(us_benchmark_series or [], ref_date, h)
        id_res = compute_horizon_return(id_benchmark_series or [], ref_date, h)

        blended_pct = None
        blended_complete = False
        alignment_ok = True
        if (w_us == 0 or us_res["complete"]) and (w_id == 0 or id_res["complete"]):
            if port_res["complete"]:
                if w_us > 0 and not _dates_aligned(port_res, us_res, max_skew_days=max_date_skew_days):
                    alignment_ok = False
                if w_id > 0 and not _dates_aligned(port_res, id_res, max_skew_days=max_date_skew_days):
                    alignment_ok = False
            us_val = (us_res["return_pct"] or 0.0) if w_us > 0 else 0.0
            id_val = (id_res["return_pct"] or 0.0) if w_id > 0 else 0.0
            years_map = {
                "1M": 1 / 12,
                "3M": 0.25,
                "YTD": max(1, (ref_date - date(ref_date.year, 1, 1)).days) / 365.25,
                "1Y": 1.0,
                "3Y": 3.0,
                "5Y": 5.0,
            }
            cash_val = (((1.0 + cash_annual_return_pct / 100.0) ** years_map[h]) - 1.0) * 100.0
            blended_pct = round(w_us * us_val + w_id * id_val + w_cash * cash_val, 2)
            blended_complete = True

        comparable = bool(port_res["complete"] and blended_complete and alignment_ok)
        outperf_vs_blended = None
        if comparable and port_res["return_pct"] is not None and blended_pct is not None:
            outperf_vs_blended = round(port_res["return_pct"] - blended_pct, 2)

        comparison[h] = {
            "portfolio": port_res,
            "sp500_total_return": us_res,
            "idx_composite": id_res,
            "blended_benchmark_pct": blended_pct,
            "comparable": comparable,
            "alignment_ok": alignment_ok,
            "outperformance_vs_blended_pct": outperf_vs_blended,
        }

    return {
        "as_of": ref_date.isoformat(),
        "notes": [
            "S&P 500 uses Total Return (^SP500TR) when provided.",
            "IDX Composite (^JKSE) is a price index in IDR; dividend total return and USD FX adjustment require external data.",
            "Outperformance is marked null whenever portfolio/benchmark history is incomplete or start/end dates skew.",
        ],
        "horizons": comparison,
    }


def compute_return_attribution(
    realized_pnl_usd: float | None = None,
    unrealized_pnl_usd: float | None = None,
    dividends_usd: float | None = None,
    fees_usd: float | None = None,
    taxes_usd: float | None = None,
    net_cashflows_usd: float | None = None,
    fx_contribution_pct: float | None = None,
    sector_pnl_usd: dict[str, float] | None = None,
    theme_pnl_usd: dict[str, float] | None = None,
) -> dict[str, Any]:
    """Summarize performance attribution separating price P&L, income, frictions, FX, cashflows, and sectors."""
    total_net = None
    if all(x is not None for x in (realized_pnl_usd, unrealized_pnl_usd, dividends_usd, fees_usd, taxes_usd)):
        total_net = round(
            float(realized_pnl_usd) + float(unrealized_pnl_usd) + float(dividends_usd) - float(fees_usd) - float(taxes_usd),
            2,
        )
    return {
        "realized_pnl_usd": realized_pnl_usd,
        "unrealized_pnl_usd": unrealized_pnl_usd,
        "dividends_usd": dividends_usd,
        "trading_fees_usd": fees_usd,
        "taxes_usd": taxes_usd,
        "net_total_gain_usd": total_net,
        "net_external_cashflows_usd": net_cashflows_usd,
        "fx_contribution_pct": fx_contribution_pct,
        "sector_contributions_usd": sector_pnl_usd or {},
        "theme_contributions_usd": theme_pnl_usd or {},
        "metric_methodology": {
            "TWR": "Evaluates investment-management skill independent of external deposit/withdrawal timing.",
            "XIRR": "Evaluates actual investor money-weighted return including deposit/withdrawal timing.",
        },
    }
