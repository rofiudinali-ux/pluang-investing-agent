#!/usr/bin/env python3
"""Zero-token market-wide US stock & IDX quality screener (v3.2, dollar-volume, leverage-safe & deterioration-aware)."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
from pathlib import Path
import shutil
import subprocess
import sys
import time
from typing import Any

from config_v3 import CONFIG_DIR, CONFIG_PATH, load_config, sync_screened_universe_candidates
from equity_research import evaluate_holding_deterioration
from portfolio_engine import analyze_portfolio_allocation

REPO_DIR = Path(__file__).resolve().parent
UV_PYTHON = str(Path.home() / ".local" / "share" / "uv" / "tools" / "yfinance-mcp" / "bin" / "python")
IDX_BIN = shutil.which("idx") or str(Path.home() / ".local" / "bin" / "idx")
SNAPSHOTS_PATH = CONFIG_DIR / "portfolio_snapshots.json"
INFO_CACHE_PATH = CONFIG_DIR / "yf_info_cache.json"
INFO_CACHE_TTL_SECONDS = 4 * 3600


def _normalize_quote_row(row: dict[str, Any], category: str, now_ms: float | None = None) -> dict[str, Any] | None:
    """Normalize a yfinance EquityQuery quote row into a clean v3.1 candidate dict."""
    sym = str(row.get("symbol", "")).upper().strip()
    if not sym or "." in sym or "^" in sym:
        return None
    if str(row.get("quoteType", "EQUITY")).upper() != "EQUITY":
        return None

    price = row.get("regularMarketPrice") or row.get("postMarketPrice") or row.get("preMarketPrice")
    if price is None or float(price) < 5.0:
        return None
    price_f = float(price)

    mcap = float(row.get("marketCap") or 0.0)
    avg_vol = float(row.get("averageDailyVolume3Month") or row.get("regularMarketVolume") or 0.0)
    pe = row.get("trailingPE")
    fwd_pe = row.get("forwardPE")
    pb = row.get("priceToBook")
    sma50 = row.get("fiftyDayAverage")
    sma200 = row.get("twoHundredDayAverage")
    first_ms = row.get("firstTradeDateMilliseconds")

    ref_ms = now_ms if now_ms is not None else time.time() * 1000.0
    age_days = None
    if first_ms:
        age_days = max(0, int((ref_ms - float(first_ms)) / 86_400_000.0))

    dist50 = ((price_f / float(sma50)) - 1.0) * 100.0 if sma50 and float(sma50) > 0 else None
    dist200 = ((price_f / float(sma200)) - 1.0) * 100.0 if sma200 and float(sma200) > 0 else None

    return {
        "symbol": sym,
        "name": str(row.get("shortName") or row.get("displayName") or sym),
        "category": category,
        "sector": row.get("sector") or row.get("sectorDisp") or "Unknown",
        "price": round(price_f, 2),
        "day_chg_pct": round(float(row.get("regularMarketChangePercent") or 0.0), 2),
        "market_cap_b": round(mcap / 1e9, 2) if mcap > 0 else None,
        "dollar_vol_m": round((avg_vol * price_f) / 1e6, 1) if avg_vol > 0 else None,
        "trailing_pe": round(float(pe), 2) if pe is not None else None,
        "forward_pe": round(float(fwd_pe), 2) if fwd_pe is not None else None,
        "price_to_book": round(float(pb), 2) if pb is not None else None,
        "dist_50d_pct": round(dist50, 2) if dist50 is not None else None,
        "dist_200d_pct": round(dist200, 2) if dist200 is not None else None,
        "age_days": age_days,
        "is_recent_ipo": bool(age_days is not None and age_days <= 540),
        "analyst_rating": row.get("averageAnalystRating"),
    }


CORE_DISCOVERY_BUCKETS = (
    "garp_all_sectors",
    "mid_large_quality",
    "smid_compounders",
    "growth_compounders",
    "fcf_reinvestment",
)
SWING_DISCOVERY_BUCKETS = ("swing_pullbacks", "swing_momentum")


def _normalize_sector_name(sector: str) -> str:
    s = (sector or "").strip()
    if s in ("Technology", "Information Technology"):
        return "Information Technology"
    if s in ("Healthcare", "Health Care"):
        return "Health Care"
    if s in ("Financial Services", "Financials"):
        return "Financials"
    if s in ("Consumer Defensive", "Consumer Staples"):
        return "Consumer Staples"
    if s in ("Consumer Cyclical", "Consumer Discretionary"):
        return "Consumer Discretionary"
    return s


def score_candidate(item: dict[str, Any], portfolio_sector_weights: dict[str, float] | None = None) -> float:
    """Rank normalized equities using sector-aware multiples, trend, liquidity, and diversification benefit."""
    score = 0.0
    fwd = item.get("forward_pe")
    pe = item.get("trailing_pe")
    pb = item.get("price_to_book")
    sec_norm = _normalize_sector_name(str(item.get("sector", "")))

    # Sector-aware valuation scoring (not a universal P/E band)
    if sec_norm == "Financials":
        if pb is not None and 0.8 <= pb <= 2.4:
            score += 2.5
        if fwd is not None and 8.0 <= fwd <= 16.0:
            score += 1.5
    elif sec_norm in ("Energy", "Utilities", "Materials"):
        use_pe = fwd if (fwd is not None and fwd > 0) else pe
        if use_pe is not None and 7.0 <= use_pe <= 18.0:
            score += 3.0
    else:
        use_pe = fwd if (fwd is not None and fwd > 0) else pe
        if use_pe is not None:
            if 10.0 <= use_pe <= 26.0:
                score += 2.8
            elif 26.0 < use_pe <= 35.0:
                score += 1.4
            elif use_pe > 55.0:
                score -= 1.5

    d200 = item.get("dist_200d_pct")
    d50 = item.get("dist_50d_pct")
    if d200 is not None:
        if 0.0 <= d200 <= 25.0:
            score += 2.0
        elif -10.0 <= d200 < 0.0:
            score += 1.0
        elif d200 > 40.0:
            score -= 1.0
    if d50 is not None and -6.0 <= d50 <= 6.0:
        score += 1.0

    dv = item.get("dollar_vol_m") or 0.0
    if dv >= 200.0:
        score += 1.5
    elif dv >= 50.0:
        score += 0.8

    # Diversification benefit based on live portfolio sector weights
    if portfolio_sector_weights is not None:
        sec_w = float(portfolio_sector_weights.get(sec_norm, 0.0))
        if sec_w == 0.0 and sec_norm not in ("Unknown", ""):
            score += 2.0
        elif sec_w > 35.0:
            score -= 2.5

    # Reward non-extended pullback setups in intact uptrends
    if item.get("category") == "swing_pullbacks":
        day_chg = float(item.get("day_chg_pct") or 0.0)
        if d200 is not None and 0.0 <= d200 <= 25.0 and d50 is not None and -5.0 <= d50 <= 3.5:
            score += 1.5
        if -4.0 <= day_chg <= 1.0:
            score += 0.6

    if item.get("category") == "new_listing":
        score += 0.5
        item["speculative_tag"] = "Speculative IPO (<18m): verify profitability, dilution & Pluang availability"

    return round(score, 2)


def _apply_sector_diversity_cap(
    bucket: list[dict[str, Any]],
    limit: int,
    max_per_overweight_sector: int = 2,
    portfolio_sector_weights: dict[str, float] | None = None,
) -> list[dict[str, Any]]:
    """Prevent overweight sectors (>35%, e.g. Tech) from monopolizing a shortlist when diversifiers exist."""
    if not portfolio_sector_weights or len(bucket) <= limit:
        return bucket[:limit]
    overweight = {sec for sec, w in portfolio_sector_weights.items() if float(w) > 35.0}
    if not overweight:
        return bucket[:limit]

    selected: list[dict[str, Any]] = []
    overflow: list[dict[str, Any]] = []
    counts: dict[str, int] = {}
    for item in bucket:
        sec_norm = _normalize_sector_name(str(item.get("sector", "")))
        if sec_norm in overweight and counts.get(sec_norm, 0) >= max_per_overweight_sector:
            overflow.append(item)
            continue
        selected.append(item)
        counts[sec_norm] = counts.get(sec_norm, 0) + 1
        if len(selected) >= limit:
            break
    if len(selected) < limit:
        selected.extend(overflow[: limit - len(selected)])
    return selected


def rank_candidates(
    raw_rows_by_category: dict[str, list[dict[str, Any]]],
    exclude_symbols: set[str] | None = None,
    limit_per_bucket: int = 5,
    now_ms: float | None = None,
    portfolio_sector_weights: dict[str, float] | None = None,
) -> dict[str, list[dict[str, Any]]]:
    """Filter, deduplicate, and rank dynamic screener rows per category."""
    excluded = {s.upper().strip() for s in (exclude_symbols or set())}
    seen_discovery: set[str] = set()
    output: dict[str, list[dict[str, Any]]] = {}

    for category, rows in raw_rows_by_category.items():
        bucket: list[dict[str, Any]] = []
        seen_local: set[str] = set()
        for row in rows:
            norm = _normalize_quote_row(row, category=category, now_ms=now_ms)
            if not norm:
                continue
            sym = norm["symbol"]
            if sym in excluded or sym in seen_local:
                continue
            if category != "curated_universe" and sym in seen_discovery:
                continue
            if category == "new_listing" and not norm["is_recent_ipo"]:
                continue
            dv = norm.get("dollar_vol_m")
            if dv is not None:
                min_dv = 10.0 if category in ("garp_all_sectors", "mid_large_quality", "growth_compounders", "fcf_reinvestment") else 5.0
                if dv < min_dv:
                    continue
            norm["score"] = score_candidate(norm, portfolio_sector_weights=portfolio_sector_weights)
            bucket.append(norm)
            seen_local.add(sym)
            if category != "curated_universe":
                seen_discovery.add(sym)

        bucket.sort(key=lambda x: (-x["score"], -(x.get("dollar_vol_m") or 0.0)))
        if category in ("curated_universe", *CORE_DISCOVERY_BUCKETS):
            output[category] = _apply_sector_diversity_cap(
                bucket, limit=limit_per_bucket, portfolio_sector_weights=portfolio_sector_weights
            )
        else:
            output[category] = bucket[:limit_per_bucket]

    return output


def enrich_candidate_fundamentals(
    item: dict[str, Any],
    info: dict[str, Any],
    now_ts: float | None = None,
    portfolio_sector_weights: dict[str, float] | None = None,
) -> dict[str, Any]:
    """Enrich a candidate dict with verified Stage-2 fundamentals and adjust quality/risk score."""
    out = dict(item)
    if not info:
        return out

    if (not out.get("sector") or out.get("sector") == "Unknown") and info.get("sector"):
        out["sector"] = info["sector"]
        out["score"] = score_candidate(out, portfolio_sector_weights=portfolio_sector_weights)

    roe = info.get("returnOnEquity")
    roa = info.get("returnOnAssets")
    op_margin = info.get("operatingMargins")
    gross_margin = info.get("grossMargins")
    rev_growth = info.get("revenueGrowth")
    fcf = info.get("freeCashflow")
    mcap = info.get("marketCap") or ((out.get("market_cap_b") or 0.0) * 1e9)
    total_debt = info.get("totalDebt")
    total_cash = info.get("totalCash")
    ebitda = info.get("ebitda")
    debt_to_eq = info.get("debtToEquity")
    peg = info.get("pegRatio") or info.get("trailingPegRatio")
    beta = info.get("beta")
    div_yield = info.get("dividendYield")
    chg_52w = info.get("52WeekChange")
    spy_52w = info.get("SandP52WeekChange")
    earn_ts = info.get("earningsTimestampStart") or info.get("earningsTimestamp")

    sec_norm = _normalize_sector_name(str(out.get("sector", "")))
    is_fin = sec_norm == "Financials"
    roe_pct = round(float(roe) * 100.0, 2) if roe is not None else None
    roa_pct = round(float(roa) * 100.0, 2) if roa is not None else None
    op_pct = round(float(op_margin) * 100.0, 2) if op_margin is not None else None
    gm_pct = round(float(gross_margin) * 100.0, 2) if gross_margin is not None else None
    rev_g_pct = round(float(rev_growth) * 100.0, 2) if rev_growth is not None else None
    fcf_yield_pct = round((float(fcf) / float(mcap)) * 100.0, 2) if (fcf is not None and mcap and float(mcap) > 0) else None
    div_pct = round(float(div_yield), 2) if div_yield is not None else None
    beta_val = round(float(beta), 2) if beta is not None else None
    rs_52w_pct = (
        round((float(chg_52w) - float(spy_52w)) * 100.0, 1)
        if (chg_52w is not None and spy_52w is not None)
        else None
    )

    net_debt_ebitda = None
    if total_debt is not None and total_cash is not None and ebitda and float(ebitda) > 0:
        net_debt_ebitda = round((float(total_debt) - float(total_cash)) / float(ebitda), 2)

    ref_ts = now_ts if now_ts is not None else time.time()
    days_to_earnings = None
    earnings_date = None
    if earn_ts:
        dt = datetime.fromtimestamp(float(earn_ts), tz=timezone.utc)
        earnings_date = dt.strftime("%Y-%m-%d")
        days_to_earnings = int((float(earn_ts) - ref_ts) // 86400)

    adj = 0.0
    flags: list[str] = []
    severe_flags: list[str] = []

    lev_inflated_roe = (not is_fin) and (
        (net_debt_ebitda is not None and net_debt_ebitda > 3.5)
        or (debt_to_eq is not None and float(debt_to_eq) > 200.0)
    )
    if roe_pct is not None:
        if roe_pct < 0.0:
            adj -= 1.2
            flags.append("Negative ROE")
            severe_flags.append("Negative ROE")
        elif lev_inflated_roe and roe_pct >= 18.0:
            adj += 0.4
            flags.append("Leverage-Inflated ROE")
        elif roe_pct >= 18.0:
            adj += 1.2
        elif roe_pct >= 12.0:
            adj += 0.6
    elif op_pct is not None and op_pct >= 18.0:
        adj += 0.8

    if not is_fin and gm_pct is not None:
        if gm_pct >= 60.0:
            adj += 1.0
        elif gm_pct >= 45.0:
            adj += 0.6

    if roa_pct is not None:
        if (is_fin and roa_pct >= 1.2) or (not is_fin and roa_pct >= 10.0):
            adj += 0.7

    if fcf_yield_pct is not None:
        if fcf_yield_pct >= 3.0:
            adj += 0.8
        elif fcf_yield_pct < 0.0:
            adj -= 1.5
            flags.append("Negative FCF")
            severe_flags.append("Negative FCF")

    if net_debt_ebitda is not None and net_debt_ebitda > 4.0:
        adj -= 1.0
        flags.append(f"High Leverage ({net_debt_ebitda}x)")
        if net_debt_ebitda > 4.5:
            severe_flags.append(f"High Leverage ({net_debt_ebitda}x)")

    if rev_g_pct is not None:
        if rev_g_pct >= 10.0:
            adj += 0.5
        elif rev_g_pct <= -5.0:
            adj -= 0.8
            flags.append(f"Revenue Contraction ({rev_g_pct:+.1f}%)")
            severe_flags.append(f"Revenue Contraction ({rev_g_pct:+.1f}%)")

    if peg is not None and 0 < float(peg) <= 1.5:
        adj += 0.6
    elif peg is not None and float(peg) > 3.5:
        adj -= 0.5

    if rs_52w_pct is not None:
        if rs_52w_pct >= 5.0:
            adj += 0.7
        elif rs_52w_pct <= -20.0:
            adj -= 0.6

    # v3.2 Indonesian tax awareness: 15% US dividend WHT penalizes high-yield slow-growing US stocks
    if div_pct is not None and div_pct >= 4.0 and rev_g_pct is not None and rev_g_pct < 5.0:
        adj -= 0.8
        flags.append("High-Yield Slow Grower (15% WHT)")

    blackout = days_to_earnings is not None and 0 <= days_to_earnings <= 7
    if blackout:
        flags.append(f"Earnings Blackout ({earnings_date})")

    out["roe_pct"] = roe_pct
    out["roa_pct"] = roa_pct
    out["op_margin_pct"] = op_pct
    out["gross_margin_pct"] = gm_pct
    out["rev_growth_pct"] = rev_g_pct
    out["fcf_yield_pct"] = fcf_yield_pct
    out["net_debt_to_ebitda"] = net_debt_ebitda
    out["dividend_yield_pct"] = div_pct
    out["beta"] = beta_val
    out["rel_strength_52w_pct"] = rs_52w_pct
    out["earnings_date"] = earnings_date
    out["earnings_blackout"] = blackout
    out["quality_flags"] = flags
    out["severe_quality_flags"] = severe_flags
    out["score"] = round(float(out.get("score", 0.0)) + adj, 2)
    return out


def _load_info_cache(ttl_seconds: int = INFO_CACHE_TTL_SECONDS) -> dict[str, dict[str, Any]]:
    if not INFO_CACHE_PATH.exists():
        return {}
    try:
        raw = json.loads(INFO_CACHE_PATH.read_text(encoding="utf-8"))
        now = time.time()
        return {
            sym: entry["info"]
            for sym, entry in (raw.get("items") or {}).items()
            if isinstance(entry, dict) and (now - float(entry.get("ts", 0))) <= ttl_seconds and isinstance(entry.get("info"), dict)
        }
    except Exception:
        return {}


def _save_info_cache(updates: dict[str, dict[str, Any]]) -> None:
    if not updates:
        return
    try:
        raw = json.loads(INFO_CACHE_PATH.read_text(encoding="utf-8")) if INFO_CACHE_PATH.exists() else {}
    except Exception:
        raw = {}
    items = raw.get("items") if isinstance(raw.get("items"), dict) else {}
    now = time.time()
    for sym, info in updates.items():
        if info:
            items[sym] = {"ts": now, "info": info}
    # Bound cache to latest 400 symbols
    if len(items) > 400:
        keep = sorted(items.items(), key=lambda kv: -float(kv[1].get("ts", 0)))[:400]
        items = dict(keep)
    INFO_CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
    INFO_CACHE_PATH.write_text(json.dumps({"items": items}) + "\n", encoding="utf-8")
    INFO_CACHE_PATH.chmod(0o600)


def _fetch_info_batch(symbols: list[str], use_cache: bool = True) -> dict[str, dict[str, Any]]:
    """Fetch Yahoo Ticker.info dictionaries concurrently with a 4h disk cache to avoid rate limits."""
    import yfinance as yf

    cached = _load_info_cache() if use_cache else {}
    results: dict[str, dict[str, Any]] = {}
    missing: list[str] = []
    for sym in symbols:
        if sym in cached:
            results[sym] = cached[sym]
        else:
            missing.append(sym)

    if not missing:
        return results

    def _one(sym: str) -> tuple[str, dict[str, Any]]:
        try:
            info = yf.Ticker(sym).info or {}
            return sym, info
        except Exception:
            return sym, {}

    fresh: dict[str, dict[str, Any]] = {}
    with ThreadPoolExecutor(max_workers=8) as pool:
        for sym, info in pool.map(_one, missing):
            results[sym] = info
            if info:
                fresh[sym] = info
    if use_cache and fresh:
        _save_info_cache(fresh)
    return results


def _info_to_quote_row(sym: str, info: dict[str, Any]) -> dict[str, Any]:
    """Normalize yf.Ticker.info into the quote-row shape used by _normalize_quote_row."""
    price = info.get("currentPrice") or info.get("regularMarketPrice") or info.get("previousClose")
    prev = info.get("previousClose") or info.get("regularMarketPreviousClose")
    chg_pct = info.get("regularMarketChangePercent")
    if chg_pct is None and price and prev and float(prev) > 0:
        chg_pct = ((float(price) / float(prev)) - 1.0) * 100.0
    return {
        "symbol": sym,
        "shortName": info.get("shortName") or info.get("longName") or sym,
        "quoteType": info.get("quoteType", "EQUITY"),
        "sector": info.get("sector") or "Unknown",
        "regularMarketPrice": price,
        "regularMarketChangePercent": chg_pct,
        "marketCap": info.get("marketCap"),
        "averageDailyVolume3Month": info.get("averageDailyVolume3Month") or info.get("averageVolume"),
        "trailingPE": info.get("trailingPE"),
        "forwardPE": info.get("forwardPE"),
        "priceToBook": info.get("priceToBook"),
        "fiftyDayAverage": info.get("fiftyDayAverage"),
        "twoHundredDayAverage": info.get("twoHundredDayAverage"),
        "firstTradeDateMilliseconds": info.get("firstTradeDateMilliseconds"),
        "averageAnalystRating": info.get("averageAnalystRating"),
    }


def _screen_paginated(
    yf: Any,
    query: Any,
    total_limit: int,
    sort_field: str,
    sort_asc: bool = False,
) -> list[dict[str, Any]]:
    """Fetch paginated EquityQuery quotes in 250-row pages without dropping rows past #120."""
    quotes: list[dict[str, Any]] = []
    offset = 0
    while len(quotes) < total_limit:
        page_size = min(250, total_limit - len(quotes))
        res = yf.screen(query, offset=offset, size=page_size, sortField=sort_field, sortAsc=sort_asc)
        batch = res.get("quotes", []) or []
        quotes.extend(batch)
        total = int(res.get("total") or 0)
        if len(batch) < page_size or (total and len(quotes) >= total):
            break
        offset += page_size
    return quotes


def _query_yfinance_screener(curated_symbols: list[str] | None = None) -> dict[str, Any]:
    """Fetch broad paginated US equities across GARP, Mid/Large, SMID, FCF Compounders, Swings, IPOs & Bench."""
    import yfinance as yf

    # Lower raw share-volume cutoffs so high-priced compounders ($300-$4,000+) pass Stage-1;
    # dollar volume ($10M+ Core / $5M+ SMID & Swing) is enforced cleanly in Python.
    q_garp = yf.EquityQuery("and", [
        yf.EquityQuery("eq", ["region", "us"]),
        yf.EquityQuery("gt", ["intradaymarketcap", 8_000_000_000]),
        yf.EquityQuery("lt", ["peratio.lasttwelvemonths", 30]),
        yf.EquityQuery("gt", ["peratio.lasttwelvemonths", 5]),
        yf.EquityQuery("gt", ["avgdailyvol3m", 150_000]),
    ])
    garp_quotes = _screen_paginated(yf, q_garp, 500, sort_field="intradaymarketcap", sort_asc=False)

    q_mid_quality = yf.EquityQuery("and", [
        yf.EquityQuery("eq", ["region", "us"]),
        yf.EquityQuery("gt", ["intradaymarketcap", 4_000_000_000]),
        yf.EquityQuery("lt", ["intradaymarketcap", 150_000_000_000]),
        yf.EquityQuery("gt", ["peratio.lasttwelvemonths", 5]),
        yf.EquityQuery("lt", ["peratio.lasttwelvemonths", 28]),
        yf.EquityQuery("gt", ["avgdailyvol3m", 150_000]),
    ])
    mid_quotes = _screen_paginated(yf, q_mid_quality, 500, sort_field="avgdailyvol3m", sort_asc=False)

    q_smid = yf.EquityQuery("and", [
        yf.EquityQuery("eq", ["region", "us"]),
        yf.EquityQuery("gt", ["intradaymarketcap", 1_000_000_000]),
        yf.EquityQuery("lt", ["intradaymarketcap", 4_000_000_000]),
        yf.EquityQuery("gt", ["peratio.lasttwelvemonths", 5]),
        yf.EquityQuery("lt", ["peratio.lasttwelvemonths", 28]),
        yf.EquityQuery("gt", ["avgdailyvol3m", 100_000]),
    ])
    smid_quotes = _screen_paginated(yf, q_smid, 500, sort_field="avgdailyvol3m", sort_asc=False)

    q_growth = yf.EquityQuery("and", [
        yf.EquityQuery("eq", ["region", "us"]),
        yf.EquityQuery("gt", ["intradaymarketcap", 4_000_000_000]),
        yf.EquityQuery("gt", ["peratio.lasttwelvemonths", 28]),
        yf.EquityQuery("lt", ["peratio.lasttwelvemonths", 65]),
        yf.EquityQuery("gt", ["avgdailyvol3m", 150_000]),
    ])
    growth_quotes = _screen_paginated(yf, q_growth, 250, sort_field="avgdailyvol3m", sort_asc=False)

    q_fcf_reinvest = yf.EquityQuery("and", [
        yf.EquityQuery("eq", ["region", "us"]),
        yf.EquityQuery("gt", ["intradaymarketcap", 4_000_000_000]),
        yf.EquityQuery("gt", ["leveredfreecashflow.lasttwelvemonths", 0]),
        yf.EquityQuery("gt", ["totalrevenues1yrgrowth.lasttwelvemonths", 10]),
        yf.EquityQuery("gt", ["avgdailyvol3m", 150_000]),
    ])
    fcf_quotes = _screen_paginated(yf, q_fcf_reinvest, 500, sort_field="intradaymarketcap", sort_asc=False)

    q_pullback = yf.EquityQuery("and", [
        yf.EquityQuery("eq", ["region", "us"]),
        yf.EquityQuery("gt", ["intradaymarketcap", 3_000_000_000]),
        yf.EquityQuery("gt", ["avgdailyvol3m", 500_000]),
        yf.EquityQuery("lt", ["percentchange", 1.5]),
        yf.EquityQuery("gt", ["percentchange", -6.0]),
    ])
    pullback_quotes = _screen_paginated(yf, q_pullback, 250, sort_field="avgdailyvol3m", sort_asc=False)

    q_swing = yf.EquityQuery("and", [
        yf.EquityQuery("eq", ["region", "us"]),
        yf.EquityQuery("gt", ["intradaymarketcap", 3_000_000_000]),
        yf.EquityQuery("gt", ["avgdailyvol3m", 500_000]),
        yf.EquityQuery("gt", ["percentchange", 1.0]),
    ])
    swing_quotes = _screen_paginated(yf, q_swing, 150, sort_field="percentchange", sort_asc=False)

    q_recent_ipo = yf.EquityQuery("and", [
        yf.EquityQuery("eq", ["region", "us"]),
        yf.EquityQuery("gt", ["intradaymarketcap", 1_000_000_000]),
        yf.EquityQuery("lt", ["intradaymarketcap", 60_000_000_000]),
        yf.EquityQuery("gt", ["quarterlyrevenuegrowth.quarterly", 10]),
        yf.EquityQuery("gt", ["avgdailyvol3m", 150_000]),
    ])
    recent_ipo_quotes = _screen_paginated(yf, q_recent_ipo, 250, sort_field="quarterlyrevenuegrowth.quarterly", sort_asc=False)

    # Also harvest any young listings (<18m) surfaced in other growth/value pools
    now_ms = time.time() * 1000.0
    ipo_cutoff_ms = now_ms - (540 * 86_400_000.0)
    seen_ipo: set[str] = {str(r.get("symbol", "")).upper() for r in recent_ipo_quotes if r.get("symbol")}
    merged_ipo = list(recent_ipo_quotes)
    for pool in (fcf_quotes, growth_quotes, mid_quotes, smid_quotes, pullback_quotes, swing_quotes):
        for r in pool:
            sym = str(r.get("symbol", "")).upper()
            first_ms = r.get("firstTradeDateMilliseconds")
            if sym and sym not in seen_ipo and first_ms and float(first_ms) >= ipo_cutoff_ms:
                merged_ipo.append(r)
                seen_ipo.add(sym)

    curated_info = _fetch_info_batch(curated_symbols or []) if curated_symbols else {}
    curated_rows = [_info_to_quote_row(sym, info) for sym, info in curated_info.items() if info]

    return {
        "buckets": {
            "curated_universe": curated_rows,
            "garp_all_sectors": garp_quotes,
            "mid_large_quality": mid_quotes,
            "smid_compounders": smid_quotes,
            "growth_compounders": growth_quotes,
            "fcf_reinvestment": fcf_quotes,
            "swing_pullbacks": pullback_quotes,
            "swing_momentum": swing_quotes,
            "new_listing": merged_ipo,
        },
        "info_cache": curated_info,
    }


def _load_latest_snapshot_context(cfg: dict[str, Any]) -> tuple[set[str], dict[str, float]]:
    if not SNAPSHOTS_PATH.exists():
        return set(), {}
    try:
        snaps = json.loads(SNAPSHOTS_PATH.read_text(encoding="utf-8")).get("snapshots", [])
        if not snaps:
            return set(), {}
        latest = snaps[-1]
        holdings = latest.get("holdings", [])
        held = {str(h.get("symbol", "")).upper() for h in holdings if h.get("symbol")}
        alloc = analyze_portfolio_allocation(holdings, float(latest.get("cash_usd", 0.0)), cfg)
        return held, alloc["sector_exposure_pct"]
    except Exception:
        return set(), {}


def _run_yf_stage1_and_enrich(
    curated_symbols: list[str],
    exclude_symbols: set[str],
    limit_per_bucket: int,
    sector_weights: dict[str, float],
) -> dict[str, Any]:
    """Execute Stage-1 EquityQuery scan + Stage-2 finalist info enrichment inside yfinance runtime."""
    payload = _query_yfinance_screener(curated_symbols=curated_symbols)
    raw_buckets = payload["buckets"]
    info_cache = dict(payload.get("info_cache", {}))

    # Over-fetch Stage-1 finalists (limit*4) so Stage-2 hard-filtering keeps full clean buckets
    stage1 = rank_candidates(
        raw_buckets,
        exclude_symbols=exclude_symbols,
        limit_per_bucket=max(limit_per_bucket * 4, limit_per_bucket),
        portfolio_sector_weights=sector_weights,
    )
    need_info = sorted({
        it["symbol"]
        for items in stage1.values()
        for it in items
        if it["symbol"] not in info_cache
    })
    if need_info:
        info_cache.update(_fetch_info_batch(need_info))

    enriched: dict[str, list[dict[str, Any]]] = {}
    for cat, items in stage1.items():
        updated_items = [
            enrich_candidate_fundamentals(it, info_cache.get(it["symbol"], {}), portfolio_sector_weights=sector_weights)
            for it in items
        ]
        if cat in CORE_DISCOVERY_BUCKETS:
            clean_core = [it for it in updated_items if not it.get("severe_quality_flags")]
            updated_items = clean_core or updated_items
        elif cat in SWING_DISCOVERY_BUCKETS:
            clean_swing = [
                it
                for it in updated_items
                if not it.get("earnings_blackout")
                and (it.get("roe_pct") is None or it["roe_pct"] >= 0.0)
                and (it.get("net_debt_to_ebitda") is None or it["net_debt_to_ebitda"] <= 4.5)
            ]
            updated_items = clean_swing
        elif cat == "new_listing":
            clean_ipo = [
                it
                for it in updated_items
                if not (
                    (it.get("roe_pct") is not None and it["roe_pct"] < 0.0)
                    and (it.get("fcf_yield_pct") is not None and it["fcf_yield_pct"] < 0.0)
                )
            ]
            if clean_ipo:
                updated_items = clean_ipo

        updated_items.sort(key=lambda x: (-x["score"], -(x.get("dollar_vol_m") or 0.0)))
        if cat in ("curated_universe", *CORE_DISCOVERY_BUCKETS):
            enriched[cat] = _apply_sector_diversity_cap(
                updated_items, limit=limit_per_bucket, portfolio_sector_weights=sector_weights
            )
        else:
            enriched[cat] = updated_items[:limit_per_bucket]

    total_scanned = sum(len(v) for v in raw_buckets.values())
    return {"raw_quotes_evaluated": total_scanned, "buckets": enriched}


def run_live_scan(limit_per_bucket: int = 5, exclude_held: bool = True) -> dict[str, Any]:
    """Run market-wide EquityQuery scan + Stage-2 enrichment using uv python if needed."""
    cfg = load_config()
    curated_symbols = [str(s).upper().strip() for s in cfg.get("outside_screening_universe", []) if str(s).strip()]
    held, sector_weights = _load_latest_snapshot_context(cfg)
    excluded = held if exclude_held else set()

    try:
        import yfinance  # noqa: F401
        res_data = _run_yf_stage1_and_enrich(curated_symbols, excluded, limit_per_bucket, sector_weights)
    except ImportError:
        if not Path(UV_PYTHON).exists():
            raise RuntimeError("yfinance package not installed and UV_PYTHON missing")
        args_payload = json.dumps({
            "curated_symbols": curated_symbols,
            "exclude_symbols": sorted(excluded),
            "limit_per_bucket": limit_per_bucket,
            "sector_weights": sector_weights,
        })
        res = subprocess.run(
            [
                UV_PYTHON,
                "-c",
                f"import sys, json; sys.path.insert(0, {str(REPO_DIR)!r}); "
                "from market_screener import _run_yf_stage1_and_enrich; "
                "p = json.loads(sys.stdin.read()); "
                "print(json.dumps(_run_yf_stage1_and_enrich(p['curated_symbols'], set(p['exclude_symbols']), p['limit_per_bucket'], p['sector_weights'])))",
            ],
            input=args_payload,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        if res.returncode != 0:
            raise RuntimeError(f"Screener subprocess failed: {res.stderr.strip()}")
        res_data = json.loads(res.stdout)

    ranked = res_data["buckets"]
    all_symbols = []
    seen_out: set[str] = set()
    for bucket in ranked.values():
        for item in bucket:
            if item["symbol"] not in seen_out:
                all_symbols.append(item["symbol"])
                seen_out.add(item["symbol"])

    return {
        "scanned_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "raw_quotes_evaluated": res_data["raw_quotes_evaluated"],
        "excluded_holdings_count": len(excluded),
        "shortlist_symbols": all_symbols,
        "buckets": ranked,
    }


def score_idx_candidate(
    row: dict[str, Any],
    min_daily_turnover_idr: float = 10_000_000_000.0,
) -> dict[str, Any] | None:
    """Score an IDX equity using multi-factor quality, growth, leverage-safe ROE, valuation, and liquidity."""
    price = float(row.get("price") or 0.0)
    vol = float(row.get("avg_volume_3m") or 0.0)
    turnover_idr = price * vol
    if price <= 0 or turnover_idr < min_daily_turnover_idr:
        return None

    roe = row.get("roe_pct")
    if roe is None or float(roe) < 8.0:
        return None
    roe_f = float(roe)

    rev_g = float(row["revenue_growth_pct"]) if row.get("revenue_growth_pct") is not None else None
    earn_g = float(row["earnings_growth_pct"]) if row.get("earnings_growth_pct") is not None else None
    if rev_g is not None and earn_g is not None and rev_g < -5.0 and earn_g < -5.0:
        return None

    sector = str(row.get("sector") or "Unknown")
    is_bank = _normalize_sector_name(sector) == "Financials"
    de = float(row["debt_to_equity"]) if row.get("debt_to_equity") is not None else None
    if not is_bank and de is not None and de > 2.5:
        return None

    roa = float(row["roa_pct"]) if row.get("roa_pct") is not None else None
    op_m = float(row["operating_margin_pct"]) if row.get("operating_margin_pct") is not None else None
    pe_fwd = float(row["pe_forward"]) if row.get("pe_forward") is not None else None
    pe_tr = float(row["pe_trailing"]) if row.get("pe_trailing") is not None else None
    pb = float(row["price_to_book"]) if row.get("price_to_book") is not None else None
    div_y = float(row["dividend_yield_pct"]) if row.get("dividend_yield_pct") is not None else None

    score = 0.0
    # Cap ROE benefit at 35% so thin-equity shrinkers cannot outrank wide-moat compounders
    score += min(min(roe_f, 35.0) / 10.0, 3.0)

    if is_bank:
        if roa is not None:
            if roa >= 2.0:
                score += 1.6
            elif roa >= 1.2:
                score += 0.9
        if op_m is not None and op_m >= 40.0:
            score += 0.8
        if pb is not None:
            if 0.6 <= pb <= 1.8:
                score += 1.2
            elif 1.8 < pb <= 2.9:
                score += 0.7
    else:
        if op_m is not None:
            if op_m >= 18.0:
                score += 1.4
            elif op_m >= 10.0:
                score += 0.7
        if roa is not None and roa >= 8.0:
            score += 0.8
        if de is not None and de <= 0.8:
            score += 0.7
        if pb is not None and 0.5 <= pb <= 4.0:
            score += 0.4

    if rev_g is not None:
        if rev_g >= 15.0:
            score += 1.5
        elif rev_g >= 5.0:
            score += 0.9
        elif rev_g < -5.0:
            score -= 1.0

    if earn_g is not None:
        if earn_g >= 15.0:
            score += 1.2
        elif earn_g >= 5.0:
            score += 0.7
        elif earn_g < -10.0:
            score -= 0.8

    use_pe = pe_fwd if (pe_fwd is not None and pe_fwd > 0) else pe_tr
    if use_pe is not None:
        if 6.0 <= use_pe <= 16.0:
            score += 1.5
        elif 16.0 < use_pe <= 22.0:
            score += 0.8

    if turnover_idr >= 100_000_000_000.0:
        score += 0.8
    elif turnover_idr >= 30_000_000_000.0:
        score += 0.4

    if div_y is not None and 3.0 <= div_y <= 9.0 and (earn_g is None or earn_g >= 0.0):
        score += 0.5

    return {
        "symbol": row.get("symbol"),
        "name": row.get("name"),
        "sector": sector,
        "quality_score": round(score, 2),
        "price_idr": price,
        "change_pct": round(float(row.get("change_pct") or 0.0), 2),
        "pe_trailing": round(pe_tr, 2) if pe_tr is not None else None,
        "pe_forward": round(pe_fwd, 2) if pe_fwd is not None else None,
        "price_to_book": round(pb, 2) if pb is not None else None,
        "roe_pct": round(roe_f, 2),
        "roa_pct": round(roa, 2) if roa is not None else None,
        "op_margin_pct": round(op_m, 2) if op_m is not None else None,
        "rev_growth_pct": round(rev_g, 1) if rev_g is not None else None,
        "earnings_growth_pct": round(earn_g, 1) if earn_g is not None else None,
        "dividend_yield_pct": round(div_y, 2) if div_y is not None else None,
        "avg_turnover_bn_idr": round(turnover_idr / 1e9, 1),
        "lot_cost_idr": round(price * 100),
    }


def run_idx_scan(limit: int = 5, min_daily_turnover_idr: float = 10_000_000_000.0) -> dict[str, Any]:
    """Zero-token IDX multi-factor liquid quality screener using verified fzn0x/idx binary."""
    idx_exe = IDX_BIN if Path(IDX_BIN).exists() else shutil.which("idx")
    if not idx_exe:
        raise RuntimeError(f"idx binary not found at {IDX_BIN} or PATH")

    res = subprocess.run(
        [
            idx_exe,
            "-o",
            "json",
            "stocks",
            "screen",
            "-f",
            "mcap>10T,pe>0,pe<25,roe>10",
            "--sort",
            "mcap",
            "--max-fundamentals",
            "100",
            "-n",
            "60",
        ],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    if res.returncode != 0:
        raise RuntimeError(f"idx screen failed: {res.stderr.strip() or res.stdout.strip()}")

    payload = json.loads(res.stdout)
    rows = payload.get("data", {}).get("rows", [])
    scored: list[dict[str, Any]] = []
    for r in rows:
        item = score_idx_candidate(r, min_daily_turnover_idr=min_daily_turnover_idr)
        if item is not None:
            scored.append(item)

    scored.sort(key=lambda x: (-x["quality_score"], -x["avg_turnover_bn_idr"]))
    finalists = scored[:limit]

    return {
        "scanned_at": payload.get("fetched_at") or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "provider": payload.get("provider"),
        "universe": payload.get("data", {}).get("universe"),
        "total_matches": payload.get("data", {}).get("total_matches"),
        "min_daily_turnover_bn_idr": round(min_daily_turnover_idr / 1e9, 1),
        "rows": finalists,
    }


def format_idx_scan_telegram(scan: dict[str, Any]) -> str:
    """Format concise multi-factor IDX screener report."""
    lines = [
        "🇮🇩 **IDX Liquid Quality Scan (`mcap>10T, Multi-Factor`)**",
        f"• Universe: {scan.get('universe')} | Matches: {scan.get('total_matches')} (turnover ≥ Rp{scan.get('min_daily_turnover_bn_idr')}B/day)",
        "",
    ]
    if not scan.get("rows"):
        lines.append("• No liquid matches found")
        return "\n".join(lines)
    for r in scan["rows"]:
        pe_txt = f"Fwd P/E {r['pe_forward']}x" if r.get("pe_forward") else (f"P/E {r['pe_trailing']}x" if r.get("pe_trailing") else "P/E N/A")
        pb_txt = f" · P/B {r['price_to_book']}x" if r.get("price_to_book") else ""
        roe_txt = f" · ROE {r['roe_pct']:.1f}%" if r.get("roe_pct") is not None else ""
        rev_txt = f" · RevG {r['rev_growth_pct']:+.1f}%" if r.get("rev_growth_pct") is not None else ""
        div_txt = f" · Div {r['dividend_yield_pct']}%" if r.get("dividend_yield_pct") is not None else ""
        lines.append(
            f"• **{r['symbol']}** (Rp{int(r['price_idr']):,}, 1 lot Rp{int(r['lot_cost_idr']):,}) — {pe_txt}{pb_txt}{roe_txt}{rev_txt}{div_txt} · Adv Rp{r['avg_turnover_bn_idr']}B"
        )
    return "\n".join(lines)


def format_scan_telegram(scan: dict[str, Any]) -> str:
    """Render concise mobile Markdown summary for Telegram or brief inclusion."""
    lines = [
        "🔭 **Market-Wide US Stock Scan (v3.2, Leverage-Safe, Zero-ETF)**",
        f"• Screened {scan['raw_quotes_evaluated']} market quotes + curated bench → {len(scan['shortlist_symbols'])} unique finalists",
    ]
    labels = {
        "curated_universe": ("🏛️ **Curated Bench Ranking (`outside_screening_universe`)**", False),
        "garp_all_sectors": ("💎 **GARP Quality (Large/Mega, All Sectors)**", False),
        "mid_large_quality": ("🌱 **Mid/Large Compounders ($4B–$150B)**", False),
        "smid_compounders": ("🔍 **SMID Quality Compounders ($1B–$4B, ≥$5M/d)**", False),
        "growth_compounders": ("🚀 **High-Growth Compounders (P/E 28–65x)**", False),
        "fcf_reinvestment": ("⚙️ **FCF Compounders (>10% RevG, +FCF)**", False),
        "swing_pullbacks": ("🎯 **Swing Pullbacks & Reclaims (No Blackouts)**", False),
        "swing_momentum": ("⚡ **Liquid Swing Movers (No Blackouts)**", False),
        "new_listing": ("🆕 **Recent IPOs / New Listings (<18m)** *(Speculative)*", True),
    }
    for key, (header, is_ipo) in labels.items():
        if key not in scan["buckets"]:
            continue
        items = scan["buckets"].get(key, [])
        lines.extend(["", header])
        if not items:
            lines.append("• None matching filter today")
            continue
        for it in items:
            pe_txt = f"Fwd P/E {it['forward_pe']}x" if it["forward_pe"] else (f"P/E {it['trailing_pe']}x" if it["trailing_pe"] else "P/E N/A")
            sma_txt = f" 200D {it['dist_200d_pct']:+.1f}%" if it["dist_200d_pct"] is not None else ""
            rs_txt = f" RS {it['rel_strength_52w_pct']:+.0f}%" if it.get("rel_strength_52w_pct") is not None else ""
            roe_txt = f" ROE {it['roe_pct']:.0f}%" if it.get("roe_pct") is not None else ""
            gm_txt = f" GM {it['gross_margin_pct']:.0f}%" if it.get("gross_margin_pct") is not None and _normalize_sector_name(str(it.get("sector", ""))) != "Financials" else ""
            beta_txt = ""
            if key in SWING_DISCOVERY_BUCKETS and it.get("beta") is not None:
                beta_txt = f" β{it['beta']:.2f}" + (" ⚠️>1(whole-share GTC)" if it["beta"] > 1.0 else "")
            sec = it.get("sector") or ""
            warn = " ⚠️Tech" if _normalize_sector_name(sec) == "Information Technology" else (f" · {sec}" if sec and sec != "Unknown" else "")
            extra = f" | Listed {it['age_days']}d ago" if is_ipo and it["age_days"] is not None else ""
            flags = f" ⚑ {'; '.join(it['quality_flags'])}" if it.get("quality_flags") else ""
            lines.append(
                f"• **{it['symbol']}** (${it['price']}, {it['day_chg_pct']:+.1f}%) — {pe_txt}{roe_txt}{gm_txt}{sma_txt}{rs_txt}{beta_txt}{warn}{extra}{flags}"
            )
    lines.extend([
        "",
        "ℹ️ *⚠️Tech flags sectors >35% cap. Core buckets filter out Neg ROE/FCF, >4.5x Debt/EBITDA & Rev contraction; Swings exclude earnings blackouts.*",
    ])
    return "\n".join(lines)


def _infer_themes(sector_norm: str, category: str) -> list[str]:
    """Infer coarse risk themes for screened candidates without inventing sub-industry exposures."""
    if sector_norm == "Information Technology":
        return ["tech_screened"]
    if sector_norm == "Energy":
        return ["energy"]
    if sector_norm == "Financials":
        return ["financials"]
    if sector_norm == "Health Care":
        return ["healthcare"]
    if category == "new_listing":
        return ["recent_ipo_speculative"]
    return [sector_norm.lower().replace(" ", "_")] if sector_norm and sector_norm != "Unknown" else []


def _extract_yf_quarters(sym: str, info: dict[str, Any]) -> list[dict[str, Any]]:
    """Extract chronological newest-first quarterly financials from yfinance statements."""
    import math
    import yfinance as yf

    t = yf.Ticker(sym)
    q_inc = getattr(t, "quarterly_income_stmt", None)
    q_cf = getattr(t, "quarterly_cashflow", None)
    if q_inc is None or getattr(q_inc, "empty", True):
        return []

    def _get_val(df: Any, candidates: tuple[str, ...], col: Any) -> float | None:
        if df is None or getattr(df, "empty", True) or col not in df.columns:
            return None
        for name in candidates:
            if name in df.index:
                val = df.at[name, col]
                try:
                    f = float(val)
                    if not math.isnan(f):
                        return f
                except Exception:
                    continue
        return None

    cols = sorted(list(q_inc.columns), reverse=True)[:7]
    rows: list[dict[str, Any]] = []
    for col in cols:
        rev = _get_val(q_inc, ("Total Revenue", "Operating Revenue"), col)
        op_inc = _get_val(q_inc, ("Operating Income", "EBIT"), col)
        gp = _get_val(q_inc, ("Gross Profit",), col)
        shares = _get_val(q_inc, ("Diluted Average Shares", "Basic Average Shares"), col)
        fcf = _get_val(q_cf, ("Free Cash Flow",), col)
        if fcf is None:
            ocf = _get_val(q_cf, ("Operating Cash Flow", "Cash Flow From Continuing Operating Activities"), col)
            capex = _get_val(q_cf, ("Capital Expenditure", "Capital Expenditures"), col)
            if ocf is not None and capex is not None:
                fcf = ocf - abs(capex)
        rows.append({
            "period": str(col)[:10],
            "revenue": rev,
            "operating_income": op_inc,
            "gross_profit": gp,
            "free_cashflow": fcf,
            "shares": shares,
        })
    return rows


def _run_yf_deterioration(holdings_meta: list[dict[str, str]]) -> list[dict[str, Any]]:
    """Run concurrent quarterly deterioration scan inside the yfinance interpreter."""
    symbols = [h["symbol"] for h in holdings_meta]
    info_map = _fetch_info_batch(symbols)

    def _scan_one(h: dict[str, str]) -> dict[str, Any]:
        sym = h["symbol"]
        info = info_map.get(sym, {})
        try:
            q_rows = _extract_yf_quarters(sym, info)
        except Exception:
            q_rows = []
        return evaluate_holding_deterioration(sym, q_rows, info=info, sector=h.get("sector", ""))

    results: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=6) as pool:
        for res in pool.map(_scan_one, holdings_meta):
            results.append(res)
    order = {"THESIS_REVIEW_REQUIRED": 0, "WATCH": 1, "OK": 2}
    results.sort(key=lambda r: (order.get(r["status"], 3), -len(r.get("warnings", [])), r["symbol"]))
    return results


def run_deterioration_scan() -> dict[str, Any]:
    """Scan all held US stocks from latest snapshot for 2-quarter deterioration & FCF/dilution stress."""
    cfg = load_config()
    held_syms, _ = _load_latest_snapshot_context(cfg)
    cls = cfg.get("classifications", {})
    meta = [
        {"symbol": s, "sector": str(cls.get(s, {}).get("sector", ""))}
        for s in sorted(held_syms)
        if str(cls.get(s, {}).get("tier", "")) != "etf"
    ]
    if not meta:
        return {"scanned_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "holdings_checked": 0, "results": []}

    try:
        import yfinance  # noqa: F401
        rows = _run_yf_deterioration(meta)
    except ImportError:
        res = subprocess.run(
            [
                UV_PYTHON,
                "-c",
                f"import sys, json; sys.path.insert(0, {str(REPO_DIR)!r}); "
                "from market_screener import _run_yf_deterioration; "
                "print(json.dumps(_run_yf_deterioration(json.loads(sys.stdin.read()))))",
            ],
            input=json.dumps(meta),
            capture_output=True,
            text=True,
            timeout=90,
            check=False,
        )
        if res.returncode != 0:
            raise RuntimeError(f"Deterioration scan failed: {res.stderr.strip()}")
        rows = json.loads(res.stdout)

    return {
        "scanned_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "holdings_checked": len(rows),
        "review_required_count": sum(1 for r in rows if r["status"] == "THESIS_REVIEW_REQUIRED"),
        "watch_count": sum(1 for r in rows if r["status"] == "WATCH"),
        "results": rows,
    }


def format_deterioration_telegram(det: dict[str, Any]) -> str:
    """Format concise 2-Quarter thesis deterioration audit summary."""
    lines = [
        "🩺 **Held-Stock Deterioration Scan (2-Quarter Rule)**",
        f"• Checked {det.get('holdings_checked', 0)} holdings | Review Required: {det.get('review_required_count', 0)} | Watch: {det.get('watch_count', 0)}",
    ]
    flagged = [r for r in det.get("results", []) if r["status"] != "OK"]
    if not flagged:
        lines.append("• All held positions clear on 2Q deterioration, FCF, leverage & dilution checks.")
        return "\n".join(lines)
    lines.append("")
    for r in flagged:
        icon = "🚨" if r["status"] == "THESIS_REVIEW_REQUIRED" else "⚠️"
        sma_txt = f" | 200D {r['dist_200d_pct']:+.1f}%" if r.get("dist_200d_pct") is not None else ""
        lines.append(f"• {icon} **{r['symbol']}** (`{r['status']}`{sma_txt}) — {'; '.join(r['warnings'])}")
    return "\n".join(lines)


def sync_scan_to_config(
    scan: dict[str, Any],
    path: Path = CONFIG_PATH,
    min_score: float = 6.0,
) -> dict[str, Any]:
    """Register/rotate ONLY clean Core compounders (never leveraged/swing/IPO noise) into portfolio_config.json."""
    candidates: list[dict[str, Any]] = []
    buckets = scan.get("buckets", {})
    universe_scores: dict[str, float] = {}
    for item in buckets.get("curated_universe", []):
        if item.get("symbol") and item.get("score") is not None:
            universe_scores[item["symbol"]] = float(item["score"])

    for category in CORE_DISCOVERY_BUCKETS:
        for item in buckets.get(category, []):
            sc = float(item.get("score") or 0.0)
            if sc < min_score or item.get("severe_quality_flags"):
                continue
            sector_norm = _normalize_sector_name(str(item.get("sector", "")))
            candidates.append(
                {
                    "symbol": item["symbol"],
                    "tier": "core",
                    "sector": sector_norm or "Unknown",
                    "themes": _infer_themes(sector_norm, category),
                    "currency": "USD",
                    "score": sc,
                    "add_to_universe": True,
                }
            )
    return sync_screened_universe_candidates(candidates, path=path, universe_scores=universe_scores)


def main() -> int:
    parser = argparse.ArgumentParser(description="Dynamic US & IDX stock screener + 2Q deterioration audit (v3.2).")
    parser.add_argument("--limit", type=int, default=5, help="Finalists per category (default 5).")
    parser.add_argument("--include-held", action="store_true", help="Do not exclude current holdings.")
    parser.add_argument("--sync-config", action="store_true", help="Safely register/rotate top qualified candidates into portfolio_config.json.")
    parser.add_argument("--idx", action="store_true", help="Also run multi-factor IDX liquid quality screen via fzn0x/idx.")
    parser.add_argument("--deterioration", action="store_true", help="Audit held stocks for 2-quarter revenue/margin/FCF deterioration.")
    parser.add_argument("--json", action="store_true", help="Print JSON output.")
    args = parser.parse_args()

    scan = run_live_scan(limit_per_bucket=args.limit, exclude_held=not args.include_held)
    if args.sync_config:
        scan["config_sync"] = sync_scan_to_config(scan)
    if args.idx:
        scan["idx_screen"] = run_idx_scan(limit=args.limit)
    if args.deterioration:
        scan["deterioration_scan"] = run_deterioration_scan()

    if args.json:
        print(json.dumps(scan, indent=2))
    else:
        print(format_scan_telegram(scan))
        if args.deterioration:
            print("\n" + format_deterioration_telegram(scan["deterioration_scan"]))
        if args.idx:
            print("\n" + format_idx_scan_telegram(scan["idx_screen"]))
        if args.sync_config:
            cs = scan["config_sync"]
            rot = f", rotated out {cs['rotated_out_universe']}" if cs.get("rotated_out_universe") else ""
            print(
                f"\n🔄 Config synced: +{len(cs['added_classifications'])} classifications {cs['added_classifications']}, "
                f"+{len(cs['added_universe'])} universe {cs['added_universe']}{rot} (total universe: {cs['total_universe']})"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
