#!/usr/bin/env python3
"""Core portfolio allocation, concentration, Pluang cost, sizing, stress-test, and safety engine (v3.2)."""

from dataclasses import dataclass, field
from datetime import date, timedelta
import math
from typing import Any

from config_v3 import ConfigValidationError, DEFAULT_CONFIG, validate_config

VALID_DECISIONS = (
    "STRONG BUY",
    "BUY",
    "ACCUMULATE",
    "HOLD",
    "WATCHLIST",
    "TRIM",
    "SELL",
)


class RiskCalculationError(ValueError):
    """Raised when position sizing or risk inputs violate safety constraints."""


def convert_currency(amount: float, from_ccy: str, to_ccy: str, usd_to_idr_rate: float) -> float:
    """Convert between USD and IDR using a validated positive FX rate."""
    if usd_to_idr_rate <= 0:
        raise ValueError(f"usd_to_idr_rate must be positive, got {usd_to_idr_rate}")
    src = from_ccy.upper().strip()
    dst = to_ccy.upper().strip()
    if src == dst:
        return float(amount)
    if src == "USD" and dst == "IDR":
        return float(amount) * float(usd_to_idr_rate)
    if src == "IDR" and dst == "USD":
        return float(amount) / float(usd_to_idr_rate)
    raise ValueError(f"Unsupported currency pair: {src} -> {dst}")


def decompose_fx_return(local_return_pct: float, fx_change_pct: float) -> dict[str, float]:
    """Combine local asset return and USD/IDR move into total IDR return (%) accurately."""
    r_loc = local_return_pct / 100.0
    r_fx = fx_change_pct / 100.0
    total_idr = ((1.0 + r_loc) * (1.0 + r_fx) - 1.0) * 100.0
    return {
        "local_return_pct": round(local_return_pct, 4),
        "fx_change_pct": round(fx_change_pct, 4),
        "total_idr_return_pct": round(total_idr, 4),
        "fx_contribution_pct": round(total_idr - local_return_pct, 4),
    }


def calculate_pluang_transaction_costs(
    market: str,
    side: str,
    notional_usd: float,
    uses_idr_conversion: bool = False,
    cfg: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Model verified Pluang US (PALN) and IDX brokerage fees, VAT, FX conversion, and regulatory costs."""
    if notional_usd <= 0:
        raise ValueError(f"notional_usd must be positive, got {notional_usd}")
    fees_cfg = (cfg or DEFAULT_CONFIG).get("pluang_fees", DEFAULT_CONFIG["pluang_fees"])
    mkt = market.upper().strip()
    sd = side.upper().strip()
    if sd not in ("BUY", "SELL"):
        raise ValueError(f"side must be BUY or SELL, got {side}")

    if mkt in ("IDX", "INDO", "ID"):
        rate_pct = float(fees_cfg.get("idx_buy_all_in_pct" if sd == "BUY" else "idx_sell_all_in_pct", 0.15 if sd == "BUY" else 0.25))
        total_fee = notional_usd * (rate_pct / 100.0)
        return {
            "market": "IDX",
            "side": sd,
            "notional_usd": round(notional_usd, 2),
            "commission_usd": round(total_fee, 4),
            "jfx_kbi_usd": 0.0,
            "vat_usd": 0.0,
            "fx_conversion_total_usd": 0.0,
            "reg_fee_usd": 0.0,
            "total_cost_usd": round(total_fee, 4),
            "total_cost_pct": round((total_fee / notional_usd) * 100.0, 4),
        }

    comm_pct = float(fees_cfg.get("us_commission_pct", 0.30)) / 100.0
    jfx_pct = float(fees_cfg.get("us_jfx_kbi_pct", 0.05)) / 100.0
    jfx_max = float(fees_cfg.get("us_jfx_kbi_max_usd", 0.10))
    vat_rate = float(fees_cfg.get("vat_rate", 0.11))
    fx_pct = float(fees_cfg.get("us_fx_conversion_pct", 0.25)) / 100.0
    reg_sell_pct = float(fees_cfg.get("us_estimated_sell_reg_fee_pct", 0.02)) / 100.0

    commission = notional_usd * comm_pct
    jfx_kbi = min(jfx_max, notional_usd * jfx_pct)
    vat = (commission + jfx_kbi) * vat_rate
    fx_cost = (notional_usd * fx_pct * (1.0 + vat_rate)) if (uses_idr_conversion and sd == "BUY") else 0.0
    reg_fee = (notional_usd * reg_sell_pct) if sd == "SELL" else 0.0
    total_cost = commission + jfx_kbi + vat + fx_cost + reg_fee

    return {
        "market": "US",
        "side": sd,
        "notional_usd": round(notional_usd, 2),
        "commission_usd": round(commission, 4),
        "jfx_kbi_usd": round(jfx_kbi, 4),
        "vat_usd": round(vat, 4),
        "fx_conversion_total_usd": round(fx_cost, 4),
        "reg_fee_usd": round(reg_fee, 4),
        "total_cost_usd": round(total_cost, 4),
        "total_cost_pct": round((total_cost / notional_usd) * 100.0, 4),
    }


def _classify_geography(currency: str, themes: set[str] | list[str]) -> str:
    tset = set(themes)
    if "china_adr" in tset:
        return "China ADR (US-Listed)"
    if str(currency).upper().strip() == "IDR":
        return "Indonesia (IDX)"
    return "United States"


def get_effective_position_tier(total_portfolio_usd: float, cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    """Resolve capital-scaled target position range and minimum entry guidance from config."""
    caps = (cfg or DEFAULT_CONFIG).get("position_caps", DEFAULT_CONFIG["position_caps"])
    tiers = caps.get("capital_position_tiers", DEFAULT_CONFIG["position_caps"]["capital_position_tiers"])
    for tier in tiers:
        max_val = tier.get("max_portfolio_usd")
        if max_val is None or total_portfolio_usd < float(max_val):
            label = f"<{float(max_val):,.0f} USD" if max_val is not None else ">25,000 USD"
            if max_val == 5000.0:
                label = "<$5,000"
            elif max_val == 25000.0:
                label = "$5,000-$25,000"
            elif max_val is None:
                label = ">$25,000"
            return {
                "tier_label": label,
                "min_positions": int(tier["min_positions"]),
                "max_positions": int(tier["max_positions"]),
                "min_new_core_usd": float(tier.get("min_new_core_usd", 50.0)),
            }
    return {
        "tier_label": "default",
        "min_positions": int(caps.get("target_positions_min", 15)),
        "max_positions": int(caps.get("target_positions_max", 25)),
        "min_new_core_usd": 50.0,
    }


def analyze_portfolio_allocation(
    holdings: list[dict[str, Any]],
    cash_usd: float,
    cfg: dict[str, Any],
    usd_to_idr_rate: float | None = None,
) -> dict[str, Any]:
    """Reconcile holdings + cash to 100% and check caps, themes, currency, geography, and drift controls."""
    validate_config(cfg)
    if cash_usd < 0:
        raise ValueError(f"cash_usd cannot be negative, got {cash_usd}")

    classifications = cfg.get("classifications", {})
    aliases = cfg.get("share_class_aliases", {})
    caps = cfg["position_caps"]
    ranges = cfg["allocation_ranges"]
    targets = cfg["allocation_targets"]
    alloc_ctrl = cfg.get("allocation_controls", DEFAULT_CONFIG["allocation_controls"])
    monitored_themes = set(cfg.get("monitored_themes", []))
    etf_lookthrough = cfg.get("etf_lookthrough", {})

    equity_total = sum(max(0.0, float(h.get("value_usd", 0.0))) for h in holdings)
    total_portfolio_usd = equity_total + float(cash_usd)
    if total_portfolio_usd <= 0:
        raise ValueError("Total portfolio value (holdings + cash) must be positive")

    bucket_totals = {"core": 0.0, "etf": 0.0, "swing": 0.0, "cash": float(cash_usd)}
    unclassified_symbols: list[str] = []
    combined_positions: dict[str, dict[str, Any]] = {}
    sector_totals: dict[str, float] = {}
    direct_theme_totals: dict[str, float] = {}
    indirect_theme_totals: dict[str, float] = {}
    theme_sectors: dict[str, set[str]] = {}
    missing_etf_lookthrough: list[str] = []
    etf_underlying_overlap: dict[str, float] = {}
    direct_symbol_weights: dict[str, float] = {}
    currency_exposure_pct: dict[str, float] = {"USD": round((float(cash_usd) / total_portfolio_usd) * 100.0, 2)}
    geography_exposure_pct: dict[str, float] = {"Cash": round((float(cash_usd) / total_portfolio_usd) * 100.0, 2)}

    for h in holdings:
        sym = str(h["symbol"]).upper().strip()
        val = float(h.get("value_usd", 0.0))
        if val < 0:
            raise ValueError(f"Holding value for {sym} cannot be negative: {val}")
        wt = (val / total_portfolio_usd) * 100.0
        direct_symbol_weights[sym] = direct_symbol_weights.get(sym, 0.0) + wt

        meta = classifications.get(sym, {})
        tier = str(h.get("tier") or meta.get("tier") or "unclassified").lower()
        sector = str(h.get("sector") or meta.get("sector") or "Unclassified")
        themes = list(h.get("themes") if h.get("themes") is not None else meta.get("themes", []))
        ccy = str(h.get("currency") or meta.get("currency") or "USD").upper().strip()

        if tier not in ("core", "etf", "swing"):
            unclassified_symbols.append(sym)
            bucket_totals["swing"] += val
            effective_tier = "swing"
        else:
            bucket_totals[tier] += val
            effective_tier = tier

        canon = aliases.get(sym, sym)
        if canon not in combined_positions:
            combined_positions[canon] = {
                "symbol": canon,
                "components": [],
                "value_usd": 0.0,
                "weight_pct": 0.0,
                "tier": effective_tier,
                "sector": sector,
                "currency": ccy,
                "themes": set(),
            }
        combined_positions[canon]["components"].append(sym)
        combined_positions[canon]["value_usd"] += val
        combined_positions[canon]["weight_pct"] += wt
        combined_positions[canon]["themes"].update(themes)

        sector_totals[sector] = sector_totals.get(sector, 0.0) + wt
        currency_exposure_pct[ccy] = round(currency_exposure_pct.get(ccy, 0.0) + wt, 2)
        geo = _classify_geography(ccy, themes)
        geography_exposure_pct[geo] = round(geography_exposure_pct.get(geo, 0.0) + wt, 2)

        for theme in themes:
            direct_theme_totals[theme] = direct_theme_totals.get(theme, 0.0) + wt
            theme_sectors.setdefault(theme, set()).add(sector)

        if effective_tier == "etf":
            lt = etf_lookthrough.get(sym)
            if not lt:
                missing_etf_lookthrough.append(sym)
            else:
                for sub_theme, sub_share in lt.get("themes", {}).items():
                    indirect_wt = wt * float(sub_share)
                    indirect_theme_totals[sub_theme] = indirect_theme_totals.get(sub_theme, 0.0) + indirect_wt
                for sub_sym, sub_share in lt.get("holdings", {}).items():
                    etf_underlying_overlap[sub_sym] = etf_underlying_overlap.get(sub_sym, 0.0) + (wt * float(sub_share))

    allocation_pcts = {k: round((v / total_portfolio_usd) * 100.0, 2) for k, v in bucket_totals.items()}
    reconciled_sum = round(sum(allocation_pcts.values()), 2)

    drift_trigger_pct = float(alloc_ctrl.get("drift_review_pct", 5.0))
    allocation_status: dict[str, dict[str, Any]] = {}
    drift_reviews: list[str] = []
    for bucket in ("core", "etf", "swing", "cash"):
        actual = allocation_pcts[bucket]
        lo, hi = ranges[bucket]
        target = targets[bucket]
        drift = round(actual - target, 2)
        state = "IN_RANGE"
        if actual < lo:
            state = "BELOW_RANGE"
        elif actual > hi:
            state = "ABOVE_RANGE"
        needs_review = abs(drift) >= drift_trigger_pct or state != "IN_RANGE"
        if needs_review and (bucket != "etf" or actual > 0):
            drift_reviews.append(f"{bucket.upper()} drift {drift:+.2f}% (actual {actual}% vs target {target}%, state {state})")
        allocation_status[bucket] = {
            "actual_pct": actual,
            "target_pct": target,
            "range_pct": [lo, hi],
            "drift_from_target_pct": drift,
            "status": state,
            "drift_review_triggered": needs_review,
        }

    # Distinguish Soft Warning, Advisory Cap Warning / Optional Hard Block, Overweight Trim Trigger
    position_breaches: list[dict[str, Any]] = []
    soft_warnings: list[str] = []
    cap_warnings: list[str] = []
    hard_purchase_blocks: list[str] = []
    hard_block = bool(alloc_ctrl.get("hard_purchase_block_at_cap", False))
    micro_positions: list[dict[str, Any]] = []
    soft_buf = float(alloc_ctrl.get("soft_warning_buffer_pct", 1.5))
    sector_soft_buf = float(alloc_ctrl.get("sector_soft_warning_buffer_pct", 5.0))
    trim_buffer = float(alloc_ctrl.get("trim_trigger_buffer_pct", caps.get("overweight_trim_buffer_pct", 3.0)))
    trim_val_aware = bool(alloc_ctrl.get("trim_requires_overvaluation_or_impairment", True))
    micro_review_days = int(caps.get("micro_position_review_days", 90))
    cap_tier = get_effective_position_tier(total_portfolio_usd, cfg)
    tier_cap_map = {
        "etf": float(caps["etf_max_pct"]),
        "core": float(caps["core_max_pct"]),
        "swing": float(caps["swing_max_pct"]),
    }

    sorted_positions = sorted(combined_positions.values(), key=lambda x: x["weight_pct"], reverse=True)
    if len(sorted_positions) > cap_tier["max_positions"]:
        soft_warnings.append(
            f"Position count ({len(sorted_positions)}) exceeds capital-tier target ({cap_tier['min_positions']}-{cap_tier['max_positions']} for {cap_tier['tier_label']})"
        )
    for pos in sorted_positions:
        cap = tier_cap_map[pos["tier"]]
        wt = pos["weight_pct"]
        if cap > 0 and (cap - soft_buf) <= wt <= cap:
            soft_warnings.append(f"{pos['symbol']} ({wt:.2f}%) approaching {pos['tier']} cap ({cap}%)")
        if wt > cap:
            msg = f"{pos['symbol']} ({wt:.2f}% > {cap}% {pos['tier']} cap)"
            cap_warnings.append(msg)
            if hard_block:
                hard_purchase_blocks.append(f"{msg}: new buys blocked")
            needs_trim = wt > (cap + trim_buffer)
            if needs_trim and trim_val_aware:
                trim_guidance = "Dilute via new deposits first if undervalued/fairly valued; trim 25-50% only if overvalued or thesis impaired"
            elif needs_trim:
                trim_guidance = "Trim 25-50% recommended above cap+trim buffer"
            else:
                trim_guidance = "Monitor concentration above tier cap"
            position_breaches.append(
                {
                    "symbol": pos["symbol"],
                    "components": pos["components"],
                    "tier": pos["tier"],
                    "weight_pct": round(wt, 2),
                    "cap_pct": cap,
                    "trim_trigger_pct": round(cap + trim_buffer, 2),
                    "trim_action_needed": needs_trim,
                    "trim_guidance": trim_guidance,
                }
            )
        if 0 < wt < float(caps["micro_position_pct"]):
            micro_positions.append(
                {
                    "symbol": pos["symbol"],
                    "weight_pct": round(wt, 2),
                    "value_usd": round(pos["value_usd"], 2),
                    "review_window_days": micro_review_days,
                    "action_guidance": f"Promote to >=3-5% on conviction or exit cleanly within {micro_review_days} days",
                }
            )

    sector_max = float(caps["sector_max_pct"])
    sector_breaches = {k: round(v, 2) for k, v in sector_totals.items() if v > sector_max}
    for sec, pct in sector_totals.items():
        if pct > sector_max:
            msg = f"Sector {sec} ({pct:.2f}% > {sector_max}% cap)"
            cap_warnings.append(msg)
            if hard_block:
                hard_purchase_blocks.append(f"{msg}: new buys blocked")
        elif pct >= (sector_max - sector_soft_buf):
            soft_warnings.append(f"Sector {sec} ({pct:.2f}%) approaching {sector_max}% cap")

    combined_theme_totals: dict[str, dict[str, Any]] = {}
    all_themes = set(direct_theme_totals) | set(indirect_theme_totals)
    for theme in sorted(all_themes):
        d_wt = direct_theme_totals.get(theme, 0.0)
        i_wt = indirect_theme_totals.get(theme, 0.0)
        tot = d_wt + i_wt
        combined_theme_totals[theme] = {
            "direct_pct": round(d_wt, 2),
            "indirect_etf_pct": round(i_wt, 2),
            "total_pct": round(tot, 2),
            "cross_sector": len(theme_sectors.get(theme, set())) > 1,
            "sectors": sorted(theme_sectors.get(theme, set())),
            "exceeds_target_max": tot > float(caps["theme_target_max_pct"]),
            "exceeds_hard_max": tot > float(caps["theme_hard_max_pct"]),
        }

    tech_cluster_value = 0.0
    for sym_info in combined_positions.values():
        if sym_info["themes"] & monitored_themes:
            tech_cluster_value += sym_info["value_usd"]
    tech_cluster_direct_pct = (tech_cluster_value / total_portfolio_usd) * 100.0
    tech_cluster_indirect_pct = min(
        sum(indirect_theme_totals.get(t, 0.0) for t in monitored_themes),
        allocation_pcts["etf"],
    )
    cluster_eff_pct = round(tech_cluster_direct_pct + tech_cluster_indirect_pct, 2)
    if cluster_eff_pct > float(caps["theme_hard_max_pct"]):
        msg = f"Correlated tech/AI cluster ({cluster_eff_pct}% > {caps['theme_hard_max_pct']}% cap)"
        cap_warnings.append(msg)
        if hard_block:
            hard_purchase_blocks.append(f"{msg}: block correlated buys")
    elif cluster_eff_pct >= float(caps["theme_target_max_pct"]):
        soft_warnings.append(f"Correlated tech/AI cluster ({cluster_eff_pct}%) above {caps['theme_target_max_pct']}% soft target")

    top5_pct = round(sum(p["weight_pct"] for p in sorted_positions[:5]), 2)
    hhi = round(sum((p["weight_pct"] / 100.0) ** 2 for p in sorted_positions), 4)

    overlap_alerts: list[dict[str, Any]] = []
    for sym, etf_wt in etf_underlying_overlap.items():
        direct_wt = direct_symbol_weights.get(sym, 0.0)
        if direct_wt > 0:
            overlap_alerts.append(
                {
                    "symbol": sym,
                    "direct_pct": round(direct_wt, 2),
                    "indirect_etf_pct": round(etf_wt, 2),
                    "effective_total_pct": round(direct_wt + etf_wt, 2),
                }
            )

    result: dict[str, Any] = {
        "total_portfolio_usd": round(total_portfolio_usd, 2),
        "equity_value_usd": round(equity_total, 2),
        "cash_usd": round(cash_usd, 2),
        "position_count": len(sorted_positions),
        "target_position_range": [caps["target_positions_min"], caps["target_positions_max"]],
        "effective_position_range": [cap_tier["min_positions"], cap_tier["max_positions"]],
        "capital_tier_guidance": cap_tier,
        "allocation_pcts": allocation_pcts,
        "reconciled_sum_pct": reconciled_sum,
        "allocation_status": allocation_status,
        "threshold_controls": {
            "hard_purchase_block_at_cap": hard_block,
            "soft_warnings": soft_warnings,
            "cap_warnings": cap_warnings,
            "hard_purchase_blocks": hard_purchase_blocks,
            "drift_reviews": drift_reviews,
            "approval_required_for_exceptions": bool(alloc_ctrl.get("require_user_approval_for_exceptions", True)),
        },
        "top5_exposure_pct": top5_pct,
        "herfindahl_index": hhi,
        "position_breaches": position_breaches,
        "micro_positions": micro_positions,
        "sector_exposure_pct": {k: round(v, 2) for k, v in sorted(sector_totals.items(), key=lambda x: -x[1])},
        "sector_breaches_pct": sector_breaches,
        "currency_exposure_pct": currency_exposure_pct,
        "geography_exposure_pct": geography_exposure_pct,
        "theme_exposure": combined_theme_totals,
        "correlated_tech_theme_cluster": {
            "monitored_themes": sorted(monitored_themes),
            "direct_dedup_pct": round(tech_cluster_direct_pct, 2),
            "indirect_etf_pct": round(tech_cluster_indirect_pct, 2),
            "combined_effective_pct": cluster_eff_pct,
            "hard_cap_pct": caps["theme_hard_max_pct"],
            "exceeds_hard_cap": cluster_eff_pct > float(caps["theme_hard_max_pct"]),
        },
        "etf_overlap_alerts": overlap_alerts,
        "missing_etf_lookthrough": sorted(set(missing_etf_lookthrough)),
        "unclassified_symbols": sorted(set(unclassified_symbols)),
    }
    if usd_to_idr_rate is not None:
        result["total_portfolio_idr"] = round(convert_currency(total_portfolio_usd, "USD", "IDR", usd_to_idr_rate), 0)
        result["usd_to_idr_rate"] = usd_to_idr_rate
    return result


def evaluate_pre_trade_impact(
    holdings: list[dict[str, Any]],
    cash_usd: float,
    candidate_symbol: str,
    trade_notional_usd: float,
    side: str,
    tier: str,
    sector: str,
    themes: list[str],
    cfg: dict[str, Any],
    currency: str = "USD",
) -> dict[str, Any]:
    """Compute exact pro-forma portfolio impact and enforce Hard Limit for New Purchases before staging an order."""
    validate_config(cfg)
    sym = candidate_symbol.upper().strip()
    sd = side.upper().strip()
    t = tier.lower().strip()
    if trade_notional_usd <= 0:
        raise ValueError("trade_notional_usd must be positive")
    if sd not in ("BUY", "SELL"):
        raise ValueError("side must be BUY or SELL")
    if t == "etf" and not cfg.get("allow_etfs", False):
        return {
            "allowed": False,
            "symbol": sym,
            "block_reasons": ["ETFs are prohibited when allow_etfs=False."],
        }

    before = analyze_portfolio_allocation(holdings, cash_usd, cfg)
    sim_holdings = [dict(h) for h in holdings]
    found = False
    for h in sim_holdings:
        if str(h["symbol"]).upper().strip() == sym:
            cur_val = float(h.get("value_usd", 0.0))
            if sd == "BUY":
                h["value_usd"] = cur_val + trade_notional_usd
            else:
                if trade_notional_usd > cur_val + 1e-6:
                    return {"allowed": False, "symbol": sym, "block_reasons": [f"Sell notional exceeds holding value (${cur_val:.2f})"]}
                h["value_usd"] = max(0.0, cur_val - trade_notional_usd)
            found = True
            break
    if not found:
        if sd == "SELL":
            return {"allowed": False, "symbol": sym, "block_reasons": [f"{sym} not held in portfolio"]}
        sim_holdings.append({"symbol": sym, "value_usd": trade_notional_usd, "tier": t, "sector": sector, "themes": themes, "currency": currency})

    new_cash = cash_usd - trade_notional_usd if sd == "BUY" else cash_usd + trade_notional_usd
    if new_cash < -1e-6:
        return {"allowed": False, "symbol": sym, "block_reasons": [f"Insufficient cash (${cash_usd:.2f} < ${trade_notional_usd:.2f})"]}

    after = analyze_portfolio_allocation(sim_holdings, max(0.0, new_cash), cfg)
    blocks: list[str] = []
    warnings: list[str] = []
    caps = cfg["position_caps"]
    hard_block = bool(cfg.get("allocation_controls", {}).get("hard_purchase_block_at_cap", False))

    if sd == "BUY":
        # Check pro-forma symbol cap
        canon = cfg.get("share_class_aliases", {}).get(sym, sym)
        cap_pct = float(caps["core_max_pct"] if t == "core" else caps["swing_max_pct"])
        pos_val = sum(float(h.get("value_usd", 0.0)) for h in sim_holdings if cfg.get("share_class_aliases", {}).get(str(h["symbol"]).upper(), str(h["symbol"]).upper()) == canon)
        proforma_wt = (pos_val / after["total_portfolio_usd"]) * 100.0
        if proforma_wt > cap_pct:
            msg = f"Pro-forma {canon} weight {proforma_wt:.2f}% exceeds {t} cap {cap_pct}%"
            warnings.append(msg)
            if hard_block:
                blocks.append(msg)

        # Sector cap check
        sec_before = before["sector_exposure_pct"].get(sector, 0.0)
        sec_after = after["sector_exposure_pct"].get(sector, 0.0)
        if sec_after > float(caps["sector_max_pct"]) and sec_after >= sec_before:
            msg = f"Pro-forma sector {sector} weight {sec_after:.2f}% exceeds {caps['sector_max_pct']}% cap"
            warnings.append(msg)
            if hard_block:
                blocks.append(msg)

        # Monitored tech/AI cluster cap
        mon = set(cfg.get("monitored_themes", []))
        if set(themes) & mon:
            cl_before = before["correlated_tech_theme_cluster"]["combined_effective_pct"]
            cl_after = after["correlated_tech_theme_cluster"]["combined_effective_pct"]
            if cl_after > float(caps["theme_hard_max_pct"]) and cl_after >= cl_before:
                msg = f"Pro-forma AI/tech theme cluster {cl_after:.2f}% exceeds {caps['theme_hard_max_pct']}% advisory cap"
                warnings.append(msg)
                if hard_block:
                    blocks.append(msg)

        # Cash lower bound check
        cash_lo = float(cfg["allocation_ranges"]["cash"][0])
        if after["allocation_pcts"]["cash"] < cash_lo:
            msg = f"Post-trade cash {after['allocation_pcts']['cash']}% drops below minimum range {cash_lo}%"
            warnings.append(msg)
            if hard_block:
                blocks.append(msg)

    return {
        "allowed": len(blocks) == 0,
        "symbol": sym,
        "side": sd,
        "before_cash_pct": before["allocation_pcts"]["cash"],
        "after_cash_pct": after["allocation_pcts"]["cash"],
        "before_sector_pct": before["sector_exposure_pct"].get(sector, 0.0),
        "after_sector_pct": after["sector_exposure_pct"].get(sector, 0.0),
        "before_theme_cluster_pct": before["correlated_tech_theme_cluster"]["combined_effective_pct"],
        "after_theme_cluster_pct": after["correlated_tech_theme_cluster"]["combined_effective_pct"],
        "warnings": warnings,
        "block_reasons": blocks,
        "proforma_allocation": after["allocation_pcts"],
    }


def run_portfolio_stress_tests(
    holdings: list[dict[str, Any]],
    cash_usd: float,
    usd_to_idr_rate: float,
    cfg: dict[str, Any],
) -> dict[str, Any]:
    """Run deterministic scenario stress tests covering market crashes, tech selloffs, single shocks, FX, and rates."""
    validate_config(cfg)
    alloc = analyze_portfolio_allocation(holdings, cash_usd, cfg, usd_to_idr_rate=usd_to_idr_rate)
    total_usd = alloc["total_portfolio_usd"]
    total_idr = total_usd * usd_to_idr_rate
    classifications = cfg.get("classifications", {})
    monitored = set(cfg.get("monitored_themes", []))
    scenarios = cfg.get("stress_tests", DEFAULT_CONFIG["stress_tests"])

    sorted_pos = sorted(holdings, key=lambda h: float(h.get("value_usd", 0.0)), reverse=True)
    top_sym = str(sorted_pos[0]["symbol"]).upper().strip() if sorted_pos else ""

    results: dict[str, dict[str, Any]] = {}
    for name, params in scenarios.items():
        eq_post_usd = 0.0
        for h in holdings:
            sym = str(h["symbol"]).upper().strip()
            val = float(h.get("value_usd", 0.0))
            meta = classifications.get(sym, {})
            themes = set(h.get("themes") if h.get("themes") is not None else meta.get("themes", []))
            sector = str(h.get("sector") or meta.get("sector") or "")
            is_tech_cluster = bool(themes & monitored) or sector in ("Information Technology", "Communication Services")

            if "equity_shock_pct" in params:
                shock = float(params["equity_shock_pct"])
            elif "tech_cluster_shock_pct" in params:
                shock = float(params["tech_cluster_shock_pct"] if is_tech_cluster else params.get("other_equity_shock_pct", -10.0))
            elif "top_holding_shock_pct" in params:
                shock = float(params["top_holding_shock_pct"] if sym == top_sym else params.get("peer_shock_pct", -10.0))
            elif "growth_tech_shock_pct" in params:
                shock = float(params["growth_tech_shock_pct"] if is_tech_cluster else params.get("defensive_value_shock_pct", -8.0))
            else:
                shock = 0.0
            eq_post_usd += max(0.0, val * (1.0 + shock / 100.0))

        fx_shock = float(params.get("fx_shock_pct", 0.0))
        post_fx = usd_to_idr_rate * (1.0 + fx_shock / 100.0)
        post_usd = eq_post_usd + cash_usd
        post_idr = post_usd * post_fx
        usd_chg_pct = ((post_usd / total_usd) - 1.0) * 100.0 if total_usd > 0 else 0.0
        idr_chg_pct = ((post_idr / total_idr) - 1.0) * 100.0 if total_idr > 0 else 0.0

        results[name] = {
            "post_portfolio_usd": round(post_usd, 2),
            "usd_impact_usd": round(post_usd - total_usd, 2),
            "usd_impact_pct": round(usd_chg_pct, 2),
            "post_portfolio_idr": round(post_idr, 0),
            "idr_impact_pct": round(idr_chg_pct, 2),
        }

    dd_review_pct = float(cfg["risk_limits"].get("portfolio_drawdown_review_pct", 15.0))
    return {
        "baseline_usd": round(total_usd, 2),
        "baseline_idr": round(total_idr, 0),
        "top_single_stock": top_sym,
        "drawdown_review_threshold_pct": dd_review_pct,
        "policy_note": "Stress drawdowns trigger fundamental & concentration review, NEVER automatic liquidation of quality compounders.",
        "scenarios": results,
    }


def compute_correlation_matrix(
    return_series: dict[str, dict[str, float]],
    min_overlap: int = 10,
) -> dict[str, Any]:
    """Compute pairwise Pearson correlations from dated return series with explicit historical-limit caveat."""
    symbols = sorted(return_series.keys())
    matrix: dict[str, dict[str, float | None]] = {s: {} for s in symbols}
    high_corr_pairs: list[dict[str, Any]] = []
    insufficient_pairs: list[tuple[str, str, int]] = []

    for i, s1 in enumerate(symbols):
        matrix[s1][s1] = 1.0 if len(return_series[s1]) >= 2 else None
        for s2 in symbols[i + 1 :]:
            common_dates = sorted(set(return_series[s1]) & set(return_series[s2]))
            n = len(common_dates)
            if n < min_overlap:
                matrix[s1][s2] = None
                matrix[s2][s1] = None
                insufficient_pairs.append((s1, s2, n))
                continue
            xs = [float(return_series[s1][d]) for d in common_dates]
            ys = [float(return_series[s2][d]) for d in common_dates]
            mx = sum(xs) / n
            my = sum(ys) / n
            num = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
            den_x = math.sqrt(sum((x - mx) ** 2 for x in xs))
            den_y = math.sqrt(sum((y - my) ** 2 for y in ys))
            if den_x == 0 or den_y == 0:
                corr = None
            else:
                corr = round(max(-1.0, min(1.0, num / (den_x * den_y))), 4)
            matrix[s1][s2] = corr
            matrix[s2][s1] = corr
            if corr is not None and corr >= 0.70:
                high_corr_pairs.append({"pair": [s1, s2], "correlation": corr, "observations": n})

    return {
        "matrix": matrix,
        "high_correlation_pairs": sorted(high_corr_pairs, key=lambda x: -x["correlation"]),
        "insufficient_overlap_pairs": insufficient_pairs,
        "caveat": "Historical correlation does not guarantee future diversification; correlations spike toward 1.0 during crisis shocks.",
    }


@dataclass
class SwingTradePlan:
    symbol: str
    portfolio_value_usd: float
    entry_price: float
    stop_loss: float
    invalidation_level: float
    target_1: float
    target_2: float | None = None
    trade_type: str = "normal"  # "normal" (0.5%) or "speculative" (0.25%)
    existing_open_swing_risk_pct: float = 0.0
    round_trip_fee_pct: float = 0.0
    fx_fee_pct: float = 0.0
    slippage_pct: float = 0.0
    gap_risk_pct: float = 0.0
    avg_daily_volume_usd: float | None = None
    min_liquidity_usd: float = 5_000_000.0
    market: str = "US"
    uses_idr_conversion: bool = False
    beta: float | None = None


def calculate_swing_position_size(plan: SwingTradePlan, cfg: dict[str, Any]) -> dict[str, Any]:
    """Calculate risk-based swing position size, costs, net R:R, Pluang stop constraints, and budget."""
    validate_config(cfg)
    risk_cfg = cfg["risk_limits"]
    caps = cfg["position_caps"]

    if plan.portfolio_value_usd <= 0:
        raise RiskCalculationError("portfolio_value_usd must be positive")
    if plan.entry_price <= 0 or plan.stop_loss <= 0 or plan.invalidation_level <= 0:
        raise RiskCalculationError("entry_price, stop_loss, and invalidation_level must be positive")
    if plan.stop_loss >= plan.entry_price:
        raise RiskCalculationError(
            f"stop_loss ({plan.stop_loss}) must be strictly below entry_price ({plan.entry_price})"
        )
    if plan.target_1 <= plan.entry_price:
        raise RiskCalculationError(
            f"target_1 ({plan.target_1}) must be strictly above entry_price ({plan.entry_price})"
        )
    if plan.target_2 is not None and plan.target_2 < plan.target_1:
        raise RiskCalculationError("target_2 must be >= target_1")
    if plan.existing_open_swing_risk_pct < 0:
        raise RiskCalculationError("existing_open_swing_risk_pct cannot be negative")

    t_type = plan.trade_type.lower().strip()
    if t_type == "normal":
        max_risk_pct = float(risk_cfg["swing_risk_normal_pct"])
    elif t_type == "speculative":
        max_risk_pct = float(risk_cfg["swing_risk_speculative_pct"])
    else:
        raise RiskCalculationError(f"trade_type must be 'normal' or 'speculative', got {plan.trade_type}")

    max_open_risk = float(risk_cfg["max_open_swing_risk_pct"])
    remaining_open_risk_pct = max_open_risk - plan.existing_open_swing_risk_pct
    if remaining_open_risk_pct <= 0:
        raise RiskCalculationError(
            f"Open swing risk budget exhausted ({plan.existing_open_swing_risk_pct}% >= {max_open_risk}%)"
        )

    effective_risk_pct = min(max_risk_pct, remaining_open_risk_pct)
    max_dollar_risk = plan.portfolio_value_usd * (effective_risk_pct / 100.0)

    total_friction_pct = max(0.0, plan.round_trip_fee_pct) + max(0.0, plan.fx_fee_pct) + max(0.0, plan.slippage_pct)
    friction_per_share = plan.entry_price * (total_friction_pct / 100.0)
    gap_buffer_per_share = plan.entry_price * (max(0.0, plan.gap_risk_pct) / 100.0)
    raw_stop_dist = plan.entry_price - plan.stop_loss
    effective_stop_dist = raw_stop_dist + friction_per_share + gap_buffer_per_share

    risk_based_shares = max_dollar_risk / effective_stop_dist
    risk_based_notional = risk_based_shares * plan.entry_price

    max_pos_notional = plan.portfolio_value_usd * (float(caps["swing_max_pct"]) / 100.0)
    capped_by_position_limit = risk_based_notional > max_pos_notional
    final_notional = min(risk_based_notional, max_pos_notional)
    final_shares = final_notional / plan.entry_price

    planned_loss_usd = final_shares * effective_stop_dist
    planned_loss_pct = (planned_loss_usd / plan.portfolio_value_usd) * 100.0
    position_weight_pct = (final_notional / plan.portfolio_value_usd) * 100.0

    # Also model real Pluang itemized fee estimate if no explicit override supplied
    pluang_est_buy = calculate_pluang_transaction_costs(
        plan.market, "BUY", max(0.01, final_notional), uses_idr_conversion=plan.uses_idr_conversion, cfg=cfg
    )
    pluang_est_sell = calculate_pluang_transaction_costs(plan.market, "SELL", max(0.01, final_notional), cfg=cfg)
    est_round_trip_usd = pluang_est_buy["total_cost_usd"] + pluang_est_sell["total_cost_usd"]

    raw_reward_t1 = plan.target_1 - plan.entry_price
    rr_gross_t1 = raw_reward_t1 / raw_stop_dist
    rr_net_t1 = max(0.0, raw_reward_t1 - friction_per_share) / effective_stop_dist
    eff_pluang_per_share = (est_round_trip_usd / final_shares) if final_shares > 0 else 0.0
    pluang_denom = raw_stop_dist + gap_buffer_per_share + max(friction_per_share, eff_pluang_per_share)
    rr_after_pluang_est = max(0.0, raw_reward_t1 - max(friction_per_share, eff_pluang_per_share)) / pluang_denom
    rr_gross_t2 = ((plan.target_2 - plan.entry_price) / raw_stop_dist) if plan.target_2 is not None else None

    market_key = plan.market.upper().strip()
    min_rr = (
        float(risk_cfg.get("min_reward_to_risk_us", risk_cfg["min_reward_to_risk"]))
        if market_key == "US"
        else float(risk_cfg.get("min_reward_to_risk_idx", risk_cfg["min_reward_to_risk"]))
    )
    passes_rr = rr_net_t1 >= min_rr and rr_after_pluang_est >= min_rr

    shares_rounded = round(final_shares, 6)
    is_fractional = abs(shares_rounded - round(shares_rounded)) > 1e-6

    warnings: list[str] = []
    if not passes_rr:
        warnings.append(
            f"Net R:R ({min(rr_net_t1, rr_after_pluang_est):.2f}x after costs) is below required minimum {min_rr:.2f}x"
        )
    if plan.invalidation_level > plan.stop_loss:
        warnings.append("Invalidation level is tighter (higher) than stop_loss")
    if capped_by_position_limit:
        warnings.append(f"Position size capped at {caps['swing_max_pct']}% single-swing limit")
    if is_fractional and market_key == "US":
        warnings.append(
            "Fractional US shares cannot use GOOD_TILL_CANCEL stops/OCO on Pluang; protective stop expires daily or requires watchlist monitoring."
        )
        frac_max_risk = float(risk_cfg.get("fractional_us_swing_max_risk_pct", 0.25))
        frac_max_beta = float(risk_cfg.get("fractional_us_swing_max_beta", 1.0))
        if planned_loss_pct > frac_max_risk + 1e-6:
            warnings.append(
                f"Fractional US swing planned loss ({planned_loss_pct:.2f}%) exceeds {frac_max_risk}% manual-stop cap; use >=1 whole share for broker GTC protection."
            )
        if plan.beta is not None and plan.beta > frac_max_beta:
            warnings.append(
                f"Fractional US swing beta ({plan.beta:.2f}) exceeds {frac_max_beta:.2f} volatility limit for manual stops."
            )
    if plan.avg_daily_volume_usd is None:
        warnings.append("Average daily dollar volume missing; liquidity unverified")
    elif plan.avg_daily_volume_usd < plan.min_liquidity_usd:
        warnings.append(
            f"ADV (${plan.avg_daily_volume_usd:,.0f}) is below minimum liquidity threshold (${plan.min_liquidity_usd:,.0f})"
        )

    return {
        "symbol": plan.symbol.upper().strip(),
        "trade_type": t_type,
        "entry_price": round(plan.entry_price, 4),
        "stop_loss": round(plan.stop_loss, 4),
        "invalidation_level": round(plan.invalidation_level, 4),
        "target_1": round(plan.target_1, 4),
        "target_2": round(plan.target_2, 4) if plan.target_2 is not None else None,
        "shares": shares_rounded,
        "is_fractional": is_fractional,
        "position_size_usd": round(final_notional, 2),
        "position_weight_pct": round(position_weight_pct, 2),
        "max_allowed_risk_pct": round(effective_risk_pct, 2),
        "planned_loss_usd": round(planned_loss_usd, 2),
        "planned_loss_pct": round(planned_loss_pct, 3),
        "combined_open_swing_risk_pct": round(plan.existing_open_swing_risk_pct + planned_loss_pct, 3),
        "estimated_pluang_round_trip_fees_usd": round(est_round_trip_usd, 4),
        "reward_to_risk_gross_t1": round(rr_gross_t1, 2),
        "reward_to_risk_net_t1": round(rr_net_t1, 2),
        "reward_to_risk_after_pluang_est_t1": round(rr_after_pluang_est, 2),
        "reward_to_risk_gross_t2": round(rr_gross_t2, 2) if rr_gross_t2 is not None else None,
        "required_min_rr": round(min_rr, 2),
        "passes_min_rr": passes_rr,
        "capped_by_position_limit": capped_by_position_limit,
        "friction_pct_assumed": round(total_friction_pct, 3),
        "warnings": warnings,
    }


def count_trading_days_between(start_day: date, end_day: date, holidays: set[date] | None = None) -> int:
    """Count weekdays excluding optional holidays from start_day (exclusive) up to end_day (inclusive)."""
    if end_day < start_day:
        return -count_trading_days_between(end_day, start_day, holidays=holidays)
    hol = holidays or set()
    cur = start_day + timedelta(days=1)
    count = 0
    while cur <= end_day:
        if cur.weekday() < 5 and cur not in hol:
            count += 1
        cur += timedelta(days=1)
    return count


def check_earnings_blackout(
    as_of_date: date,
    earnings_date: date | None,
    blackout_trading_days: int = 5,
    holidays: set[date] | None = None,
) -> dict[str, Any]:
    """Determine whether as_of_date falls within the N-trading-day pre-earnings blackout."""
    if earnings_date is None:
        return {
            "status": "UNKNOWN",
            "in_blackout": None,
            "trading_days_until_earnings": None,
            "blackout_window_days": blackout_trading_days,
            "message": "Next earnings date unavailable; verify before staging lump-sum or swing buys.",
        }
    tdays = count_trading_days_between(as_of_date, earnings_date, holidays=holidays)
    in_blackout = 0 <= tdays <= blackout_trading_days
    return {
        "status": "BLACKOUT" if in_blackout else ("PAST" if tdays < 0 else "CLEAR"),
        "in_blackout": in_blackout,
        "trading_days_until_earnings": tdays,
        "blackout_window_days": blackout_trading_days,
        "earnings_date": earnings_date.isoformat(),
    }


def validate_recommendation_decision(
    decision: str,
    missing_critical_data: list[str] | None = None,
) -> dict[str, Any]:
    """Enforce allowed v3.1 decisions and block STRONG BUY when critical financial data is missing."""
    dec = decision.upper().strip()
    if dec not in VALID_DECISIONS:
        raise ValueError(f"Decision '{decision}' must be one of {VALID_DECISIONS}")
    missing = [m for m in (missing_critical_data or []) if m]
    if dec == "STRONG BUY" and missing:
        return {
            "approved": False,
            "requested_decision": dec,
            "effective_decision": "WATCHLIST",
            "reason": f"STRONG BUY blocked due to missing critical financial data: {', '.join(missing)}",
        }
    return {
        "approved": True,
        "requested_decision": dec,
        "effective_decision": dec,
        "reason": "OK",
    }


@dataclass
class TradeSafetyCheck:
    rationale: str = ""
    portfolio_impact: str = ""
    sizing_and_risk: str = ""
    itemized_quote: dict[str, Any] | None = None
    checklist_summary: dict[str, Any] | None = None
    explicit_user_confirmation: bool = False
    is_real_order: bool = True
    kill_switch_active: bool = False


def validate_trade_proposal(proposal: TradeSafetyCheck) -> dict[str, Any]:
    """Verify mandatory execution-safety requirements before authorizing any order."""
    failures: list[str] = []
    if proposal.kill_switch_active:
        failures.append("Global kill switch is ACTIVE")
    if not proposal.rationale.strip():
        failures.append("Missing investment rationale")
    if not proposal.portfolio_impact.strip():
        failures.append("Missing complete portfolio impact")
    if not proposal.sizing_and_risk.strip():
        failures.append("Missing position size and risk calculations")
    if not proposal.itemized_quote or not proposal.itemized_quote.get("symbol"):
        failures.append("Missing itemized Pluang order quote")
    if not proposal.checklist_summary:
        failures.append("Missing checklist pass/fail summary")
    if proposal.is_real_order and not proposal.explicit_user_confirmation:
        failures.append("Missing explicit user confirmation (never execute automatically)")

    return {
        "authorized": len(failures) == 0,
        "missing_requirements": failures,
    }
