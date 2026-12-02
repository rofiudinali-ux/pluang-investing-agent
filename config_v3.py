#!/usr/bin/env python3
"""Configuration loader, tamper-check, and strict validator for Pluang Portfolio System v3.2."""

import copy
import hashlib
import json
from pathlib import Path
from typing import Any

CONFIG_DIR = Path.home() / ".config" / "pluang-agent"
CONFIG_PATH = CONFIG_DIR / "portfolio_config.json"

PROTECTED_LIMIT_KEYS = (
    "allow_etfs",
    "allocation_targets",
    "allocation_ranges",
    "allocation_controls",
    "position_caps",
    "risk_limits",
    "execution_safety",
)


class ConfigValidationError(ValueError):
    """Raised when portfolio configuration violates v3.2 integrity constraints."""


DEFAULT_CONFIG: dict[str, Any] = {
    "version": "3.2",
    "allow_etfs": False,
    "base_currencies": ["USD", "IDR"],
    "allocation_targets": {
        "core": 80.0,
        "etf": 0.0,
        "swing": 10.0,
        "cash": 10.0,
    },
    "allocation_ranges": {
        "core": [70.0, 90.0],
        "etf": [0.0, 0.0],
        "swing": [5.0, 15.0],
        "cash": [3.0, 15.0],
    },
    "allocation_controls": {
        "soft_warning_buffer_pct": 1.5,
        "sector_soft_warning_buffer_pct": 5.0,
        "hard_purchase_block_at_cap": False,
        "drift_review_pct": 5.0,
        "trim_trigger_buffer_pct": 3.0,
        "dilute_undervalued_overweight_via_new_cash_first": True,
        "trim_requires_overvaluation_or_impairment": True,
        "require_user_approval_for_exceptions": True,
    },
    "position_caps": {
        "etf_max_pct": 0.0,
        "core_max_pct": 12.0,
        "swing_max_pct": 5.0,
        "sector_max_pct": 35.0,
        "theme_target_max_pct": 30.0,
        "theme_hard_max_pct": 35.0,
        "micro_position_pct": 1.5,
        "micro_position_review_days": 90,
        "overweight_trim_buffer_pct": 3.0,
        "target_positions_min": 15,
        "target_positions_max": 25,
        "capital_position_tiers": [
            {"max_portfolio_usd": 5000.0, "min_positions": 6, "max_positions": 10, "min_new_core_usd": 50.0},
            {"max_portfolio_usd": 25000.0, "min_positions": 10, "max_positions": 16, "min_new_core_usd": 150.0},
            {"max_portfolio_usd": None, "min_positions": 15, "max_positions": 25, "min_new_core_usd": 250.0},
        ],
    },
    "risk_limits": {
        "swing_risk_normal_pct": 0.5,
        "swing_risk_speculative_pct": 0.25,
        "max_open_swing_risk_pct": 2.0,
        "min_reward_to_risk": 2.0,
        "min_reward_to_risk_us": 2.5,
        "min_reward_to_risk_idx": 2.0,
        "fractional_us_swing_max_risk_pct": 0.25,
        "fractional_us_swing_max_beta": 1.0,
        "min_trades_before_swing_scale": 50,
        "recommended_trades_min": 50,
        "recommended_trades_max": 100,
        "swing_target_range_pct": [10.0, 15.0],
        "earnings_blackout_trading_days": 5,
        "target1_scale_out_pct": 50.0,
        "portfolio_drawdown_review_pct": 15.0,
    },
    "tax_profile": {
        "residency": "ID",
        "us_realized_gains_tax_type": "progressive_pph",
        "idx_sell_final_tax_pct": 0.1,
        "us_dividend_wht_pct": 15.0,
    },
    "deposit_routing": {
        "min_fx_batch_usd": 100.0,
        "priority_order": [
            "restore_cash_floor",
            "non_correlated_core_diversifiers",
            "underweight_core_compounders",
        ],
    },
    "cash_regimes": {
        "attractive_opportunities": [3.0, 5.0],
        "normal": [5.0, 10.0],
        "elevated_uncertainty": [10.0, 15.0],
        "systemic_uncertainty_max": 20.0,
    },
    "quality_preferences": {
        "preferred_roic_pct": 15.0,
        "require_positive_fcf": True,
        "consecutive_deterioration_quarters": 2,
    },
    "execution_safety": {
        "default_mode": "READ_ONLY",  # READ_ONLY | DRY_RUN | LIVE_CONFIRMED_ONLY
        "kill_switch_active": False,
        "quote_tolerance_pct": 0.5,
        "us_quote_max_age_seconds": 120,
        "idx_quote_max_age_seconds": 240,
        "market_data_max_age_seconds": 300,
        "require_live_account_reconciliation": True,
        "block_retry_on_ambiguous_timeout": True,
        "fractional_gtc_allowed": False,
        "require_separate_cancel_confirmation": True,
    },
    "pluang_fees": {
        "us_commission_pct": 0.30,  # 0.30% Regular (user may set 0.20% for Pluang Plus)
        "us_jfx_kbi_pct": 0.05,
        "us_jfx_kbi_max_usd": 0.10,
        "vat_rate": 0.11,
        "us_fx_conversion_pct": 0.25,
        "us_estimated_sell_reg_fee_pct": 0.02,
        "idx_buy_all_in_pct": 0.15,
        "idx_sell_all_in_pct": 0.25,
        "us_dividend_withholding_non_lev_pct": 15.0,
    },
    "data_quality": {
        "max_fundamental_age_days": 120,
        "max_quote_age_seconds": 300,
        "require_source_provenance": True,
    },
    "stress_tests": {
        "broad_market_decline_20": {"equity_shock_pct": -20.0},
        "broad_market_crash_30": {"equity_shock_pct": -30.0},
        "tech_ai_selloff_35": {"tech_cluster_shock_pct": -35.0, "other_equity_shock_pct": -12.0},
        "major_holding_shock_40": {"top_holding_shock_pct": -40.0, "peer_shock_pct": -15.0},
        "usd_idr_shock_neg15": {"fx_shock_pct": -15.0},
        "usd_idr_shock_pos15": {"fx_shock_pct": 15.0},
        "high_rates_duration_shock": {"growth_tech_shock_pct": -25.0, "defensive_value_shock_pct": -8.0},
        "correlated_shock_crash": {"equity_shock_pct": -28.0, "fx_shock_pct": 8.0},
    },
    "benchmarks": {
        "us_equities": "^SP500TR",
        "id_equities": "^JKSE",
        "fx_pair": "USDIDR=X",
        "blended_weights": {
            "us_equities": 0.90,
            "id_equities": 0.0,
            "cash": 0.10,
        },
    },
    "monitored_themes": [
        "ai",
        "semiconductors",
        "cloud_infrastructure",
        "data_centers",
    ],
    "share_class_aliases": {
        "GOOGL": "GOOG",
    },
    "outside_screening_universe": [
        "V",
        "MA",
        "JPM",
        "UNH",
        "ABBV",
        "LLY",
        "JNJ",
        "MRK",
        "COST",
        "HD",
        "PG",
        "WMT",
        "KO",
        "PEP",
        "XOM",
        "CVX",
        "CAT",
        "LIN",
        "MDT",
    ],
    "classifications": {
        "NVDA": {"tier": "core", "sector": "Information Technology", "themes": ["ai", "semiconductors", "data_centers"], "currency": "USD"},
        "AVGO": {"tier": "core", "sector": "Information Technology", "themes": ["ai", "semiconductors", "cloud_infrastructure", "data_centers"], "currency": "USD"},
        "ORCL": {"tier": "core", "sector": "Information Technology", "themes": ["ai", "cloud_infrastructure", "data_centers"], "currency": "USD"},
        "SPCX": {"tier": "swing", "sector": "Industrials", "themes": ["space_tech"], "currency": "USD"},
        "GOOG": {"tier": "core", "sector": "Communication Services", "themes": ["ai", "cloud_infrastructure"], "currency": "USD"},
        "GOOGL": {"tier": "core", "sector": "Communication Services", "themes": ["ai", "cloud_infrastructure"], "currency": "USD"},
        "MU": {"tier": "swing", "sector": "Information Technology", "themes": ["ai", "semiconductors", "data_centers"], "currency": "USD"},
        "ASML": {"tier": "core", "sector": "Information Technology", "themes": ["semiconductors"], "currency": "USD"},
        "CRM": {"tier": "core", "sector": "Information Technology", "themes": ["cloud_infrastructure", "ai"], "currency": "USD"},
        "TSM": {"tier": "core", "sector": "Information Technology", "themes": ["ai", "semiconductors"], "currency": "USD"},
        "TSLA": {"tier": "swing", "sector": "Consumer Discretionary", "themes": ["ev", "ai"], "currency": "USD"},
        "LI": {"tier": "swing", "sector": "Consumer Discretionary", "themes": ["ev", "china_adr"], "currency": "USD"},
        "XPEV": {"tier": "swing", "sector": "Consumer Discretionary", "themes": ["ev", "china_adr"], "currency": "USD"},
        "ANET": {"tier": "core", "sector": "Information Technology", "themes": ["ai", "cloud_infrastructure", "data_centers"], "currency": "USD"},
        "SNPS": {"tier": "core", "sector": "Information Technology", "themes": ["semiconductors", "ai"], "currency": "USD"},
        "NIO": {"tier": "swing", "sector": "Consumer Discretionary", "themes": ["ev", "china_adr"], "currency": "USD"},
        "CEG": {"tier": "swing", "sector": "Utilities", "themes": ["ai", "data_centers"], "currency": "USD"},
        "VRT": {"tier": "swing", "sector": "Industrials", "themes": ["ai", "data_centers"], "currency": "USD"},
        "SPY": {"tier": "etf", "sector": "Broad Market ETF", "themes": ["us_large_cap"], "currency": "USD"},
        "VOO": {"tier": "etf", "sector": "Broad Market ETF", "themes": ["us_large_cap"], "currency": "USD"},
        "VTI": {"tier": "etf", "sector": "Broad Market ETF", "themes": ["us_total_market"], "currency": "USD"},
        "SCHD": {"tier": "etf", "sector": "Broad Market ETF", "themes": ["us_dividend_value"], "currency": "USD"},
        "QQQ": {"tier": "etf", "sector": "Broad Market ETF", "themes": ["ai", "cloud_infrastructure", "semiconductors"], "currency": "USD"},
        "JPM": {"tier": "swing", "sector": "Financials", "themes": ["us_banks"], "currency": "USD"},
        "V": {"tier": "core", "sector": "Financials", "themes": ["payments"], "currency": "USD"},
        "MA": {"tier": "core", "sector": "Financials", "themes": ["payments"], "currency": "USD"},
        "LLY": {"tier": "core", "sector": "Health Care", "themes": ["pharma_glp1"], "currency": "USD"},
        "UNH": {"tier": "core", "sector": "Health Care", "themes": ["managed_care"], "currency": "USD"},
        "ABBV": {"tier": "core", "sector": "Health Care", "themes": ["biopharma"], "currency": "USD"},
        "MRK": {"tier": "core", "sector": "Health Care", "themes": ["biopharma"], "currency": "USD"},
        "JNJ": {"tier": "core", "sector": "Health Care", "themes": ["pharma_medtech"], "currency": "USD"},
        "MDT": {"tier": "core", "sector": "Health Care", "themes": ["medtech"], "currency": "USD"},
        "COST": {"tier": "core", "sector": "Consumer Staples", "themes": ["retail_membership"], "currency": "USD"},
        "HD": {"tier": "core", "sector": "Consumer Discretionary", "themes": ["home_improvement"], "currency": "USD"},
        "KO": {"tier": "core", "sector": "Consumer Staples", "themes": ["beverages"], "currency": "USD"},
        "PEP": {"tier": "core", "sector": "Consumer Staples", "themes": ["beverages_snacks"], "currency": "USD"},
        "CVX": {"tier": "swing", "sector": "Energy", "themes": ["energy"], "currency": "USD"},
        "PG": {"tier": "core", "sector": "Consumer Staples", "themes": ["consumer_defensive"], "currency": "USD"},
        "WMT": {"tier": "core", "sector": "Consumer Staples", "themes": ["retail"], "currency": "USD"},
        "XOM": {"tier": "swing", "sector": "Energy", "themes": ["energy"], "currency": "USD"},
        "CAT": {"tier": "swing", "sector": "Industrials", "themes": ["industrial_capex"], "currency": "USD"},
        "LIN": {"tier": "core", "sector": "Materials", "themes": ["industrial_gases"], "currency": "USD"},
    },
    "etf_lookthrough": {},
}


def deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """Recursively merge user overrides onto default configuration."""
    out = copy.deepcopy(base)
    for key, val in override.items():
        if isinstance(val, dict) and isinstance(out.get(key), dict):
            out[key] = deep_merge(out[key], val)
        else:
            out[key] = copy.deepcopy(val)
    return out


def compute_protected_policy_hash(cfg: dict[str, Any]) -> str:
    """Return a deterministic SHA-256 fingerprint over risk/execution safety settings."""
    payload = {k: cfg.get(k) for k in PROTECTED_LIMIT_KEYS}
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def verify_protected_limits_unchanged(
    baseline_cfg: dict[str, Any],
    candidate_cfg: dict[str, Any],
    allow_explicit_user_override: bool = False,
) -> dict[str, Any]:
    """Block unauthorized loosening/modification of risk & safety limits by automated code/LLMs."""
    h_base = compute_protected_policy_hash(baseline_cfg)
    h_cand = compute_protected_policy_hash(candidate_cfg)
    if h_base == h_cand:
        return {"valid": True, "changed": False, "hash": h_cand}
    diffs = [k for k in PROTECTED_LIMIT_KEYS if baseline_cfg.get(k) != candidate_cfg.get(k)]
    if not allow_explicit_user_override:
        raise ConfigValidationError(
            f"Protected risk/safety sections modified without user authorization: {', '.join(diffs)}"
        )
    return {"valid": True, "changed": True, "modified_sections": diffs, "hash": h_cand}


def validate_config(cfg: dict[str, Any]) -> dict[str, Any]:
    """Validate portfolio targets, ranges, caps, risk limits, fee bounds, and execution safety."""
    targets = cfg.get("allocation_targets", {})
    ranges = cfg.get("allocation_ranges", {})
    required_buckets = ("core", "etf", "swing", "cash")
    for bucket in required_buckets:
        if bucket not in targets:
            raise ConfigValidationError(f"Missing allocation_targets['{bucket}']")
        if bucket not in ranges or not isinstance(ranges[bucket], (list, tuple)) or len(ranges[bucket]) != 2:
            raise ConfigValidationError(f"allocation_ranges['{bucket}'] must be a [min, max] pair")

    target_sum = sum(float(targets[b]) for b in required_buckets)
    if abs(target_sum - 100.0) > 1e-4:
        raise ConfigValidationError(f"allocation_targets must sum to 100.0%, got {target_sum:.4f}%")

    min_sum = 0.0
    max_sum = 0.0
    for bucket in required_buckets:
        t = float(targets[bucket])
        lo, hi = float(ranges[bucket][0]), float(ranges[bucket][1])
        if t < 0 or lo < 0 or hi > 100 or lo > hi:
            raise ConfigValidationError(f"Invalid range/target for '{bucket}': target={t}, range=[{lo}, {hi}]")
        if not (lo <= t <= hi):
            raise ConfigValidationError(f"Target for '{bucket}' ({t}%) must sit inside range [{lo}%, {hi}%]")
        min_sum += lo
        max_sum += hi

    if min_sum > 100.0 + 1e-4 or max_sum < 100.0 - 1e-4:
        raise ConfigValidationError(
            f"allocation_ranges cannot reconcile to 100%: min sum={min_sum:.2f}%, max sum={max_sum:.2f}%"
        )

    allow_etfs = bool(cfg.get("allow_etfs", False))
    if not allow_etfs:
        if float(targets["etf"]) != 0.0 or [float(x) for x in ranges["etf"]] != [0.0, 0.0]:
            raise ConfigValidationError(
                "When allow_etfs is False, allocation_targets['etf'] and allocation_ranges['etf'] must be 0"
            )

    caps = cfg.get("position_caps", {})
    for key in ("core_max_pct", "swing_max_pct", "sector_max_pct", "theme_target_max_pct", "theme_hard_max_pct"):
        val = float(caps.get(key, -1))
        if not (0 < val <= 100):
            raise ConfigValidationError(f"position_caps['{key}'] must be in (0, 100], got {val}")
    etf_max = float(caps.get("etf_max_pct", -1))
    if not allow_etfs:
        if etf_max < 0 or etf_max > 100:
            raise ConfigValidationError(f"position_caps['etf_max_pct'] must be in [0, 100], got {etf_max}")
    else:
        if not (0 < etf_max <= 100):
            raise ConfigValidationError(f"position_caps['etf_max_pct'] must be in (0, 100], got {etf_max}")
        if float(caps["core_max_pct"]) > etf_max:
            raise ConfigValidationError("position_caps must satisfy core_max_pct <= etf_max_pct when ETFs enabled")
    if float(caps["swing_max_pct"]) > float(caps["core_max_pct"]):
        raise ConfigValidationError("position_caps must satisfy swing_max_pct <= core_max_pct")
    if float(caps["theme_target_max_pct"]) > float(caps["theme_hard_max_pct"]):
        raise ConfigValidationError("theme_target_max_pct cannot exceed theme_hard_max_pct")
    if int(caps.get("target_positions_min", 1)) > int(caps.get("target_positions_max", 0)):
        raise ConfigValidationError("target_positions_min cannot exceed target_positions_max")
    if int(caps.get("micro_position_review_days", 90)) < 1:
        raise ConfigValidationError("micro_position_review_days must be >= 1")
    for tier in caps.get("capital_position_tiers", []):
        if int(tier.get("min_positions", 0)) < 1 or int(tier.get("min_positions", 0)) > int(tier.get("max_positions", 0)):
            raise ConfigValidationError(f"Invalid capital_position_tiers entry: {tier}")

    alloc_ctrl = cfg.get("allocation_controls", {})
    if float(alloc_ctrl.get("soft_warning_buffer_pct", 1.5)) < 0:
        raise ConfigValidationError("allocation_controls['soft_warning_buffer_pct'] must be >= 0")
    if float(alloc_ctrl.get("drift_review_pct", 5.0)) <= 0:
        raise ConfigValidationError("allocation_controls['drift_review_pct'] must be > 0")
    if float(alloc_ctrl.get("trim_trigger_buffer_pct", 3.0)) < 0:
        raise ConfigValidationError("allocation_controls['trim_trigger_buffer_pct'] must be >= 0")

    risk = cfg.get("risk_limits", {})
    normal_r = float(risk.get("swing_risk_normal_pct", -1))
    spec_r = float(risk.get("swing_risk_speculative_pct", -1))
    open_r = float(risk.get("max_open_swing_risk_pct", -1))
    rr = float(risk.get("min_reward_to_risk", -1))
    rr_us = float(risk.get("min_reward_to_risk_us", rr))
    rr_idx = float(risk.get("min_reward_to_risk_idx", rr))
    frac_risk = float(risk.get("fractional_us_swing_max_risk_pct", spec_r))
    scale_out = float(risk.get("target1_scale_out_pct", -1))
    if not (0 < spec_r <= normal_r <= open_r <= 100):
        raise ConfigValidationError(
            f"Invalid swing risk hierarchy: spec={spec_r}, normal={normal_r}, max_open={open_r}"
        )
    if rr < 1.0 or rr_us < 1.0 or rr_idx < 1.0:
        raise ConfigValidationError(f"min_reward_to_risk thresholds must be >= 1.0 (got {rr}, US={rr_us}, IDX={rr_idx})")
    if not (0 < frac_risk <= normal_r):
        raise ConfigValidationError(f"fractional_us_swing_max_risk_pct must be in (0, {normal_r}], got {frac_risk}")
    if not (0 < scale_out <= 100):
        raise ConfigValidationError(f"target1_scale_out_pct must be in (0, 100], got {scale_out}")
    if int(risk.get("earnings_blackout_trading_days", -1)) < 0:
        raise ConfigValidationError("earnings_blackout_trading_days must be >= 0")
    if int(risk.get("min_trades_before_swing_scale", 0)) < 1:
        raise ConfigValidationError("min_trades_before_swing_scale must be >= 1")

    exec_safety = cfg.get("execution_safety", {})
    mode = str(exec_safety.get("default_mode", "READ_ONLY")).upper().strip()
    if mode not in ("READ_ONLY", "DRY_RUN", "LIVE_CONFIRMED_ONLY"):
        raise ConfigValidationError(f"Invalid execution_safety['default_mode']: {mode}")
    if float(exec_safety.get("quote_tolerance_pct", 0.5)) <= 0:
        raise ConfigValidationError("execution_safety['quote_tolerance_pct'] must be > 0")
    if int(exec_safety.get("market_data_max_age_seconds", 300)) <= 0:
        raise ConfigValidationError("execution_safety['market_data_max_age_seconds'] must be > 0")

    weights = cfg.get("benchmarks", {}).get("blended_weights", {})
    if weights:
        w_sum = sum(float(v) for v in weights.values())
        if any(float(v) < 0 for v in weights.values()) or abs(w_sum - 1.0) > 1e-4:
            raise ConfigValidationError(
                f"benchmarks.blended_weights must be non-negative and sum to 1.0, got {w_sum}"
            )

    universe = cfg.get("outside_screening_universe")
    if universe is not None and (
        not isinstance(universe, list) or not all(isinstance(s, str) and s.strip() for s in universe)
    ):
        raise ConfigValidationError("outside_screening_universe must be a list of non-empty ticker strings")

    return cfg


def load_config(path: Path = CONFIG_PATH, create_if_missing: bool = True) -> dict[str, Any]:
    """Load configuration from disk, merge defaults, validate, and optionally persist default file."""
    if path.exists():
        raw = json.loads(path.read_text(encoding="utf-8"))
        merged = deep_merge(DEFAULT_CONFIG, raw)
        return validate_config(merged)
    cfg = validate_config(copy.deepcopy(DEFAULT_CONFIG))
    if create_if_missing:
        save_config(cfg, path)
    return cfg


def save_config(cfg: dict[str, Any], path: Path = CONFIG_PATH) -> None:
    """Validate and save portfolio configuration with owner-only permissions."""
    validated = validate_config(cfg)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(validated, indent=2) + "\n", encoding="utf-8")
    path.chmod(0o600)


def sync_screened_universe_candidates(
    candidates: list[dict[str, Any]],
    path: Path = CONFIG_PATH,
    max_universe_size: int = 100,
    universe_scores: dict[str, float] | None = None,
) -> dict[str, Any]:
    """Safely register/rotate screened non-ETF candidates while leaving PROTECTED_LIMIT_KEYS unchanged."""
    baseline = load_config(path, create_if_missing=True)
    updated = copy.deepcopy(baseline)
    classifications = updated.setdefault("classifications", {})
    universe = list(updated.get("outside_screening_universe", []))
    universe_set = {s.upper().strip() for s in universe}
    scores_map: dict[str, float] = {
        str(k).upper().strip(): float(v)
        for k, v in (updated.get("outside_universe_scores") or {}).items()
        if isinstance(v, (int, float))
    }
    if universe_scores:
        for k, v in universe_scores.items():
            if isinstance(v, (int, float)):
                scores_map[str(k).upper().strip()] = round(float(v), 2)

    protected_seeds = set(DEFAULT_CONFIG.get("outside_screening_universe", []))
    added_classifications: list[str] = []
    added_universe: list[str] = []
    rotated_out: list[str] = []

    for item in candidates:
        sym = str(item.get("symbol", "")).upper().strip()
        if not sym or "." in sym or "^" in sym:
            continue
        tier = str(item.get("tier", "swing")).lower().strip()
        if tier == "etf" or tier not in ("core", "swing"):
            continue
        sector = str(item.get("sector", "")).strip() or "Unknown"
        themes = [str(t).strip() for t in (item.get("themes") or []) if str(t).strip()]
        currency = str(item.get("currency", "USD")).upper().strip() or "USD"
        cand_score = item.get("score")
        if isinstance(cand_score, (int, float)):
            scores_map[sym] = round(float(cand_score), 2)

        if sym not in classifications:
            classifications[sym] = {
                "tier": tier,
                "sector": sector,
                "themes": themes,
                "currency": currency,
            }
            added_classifications.append(sym)

        if bool(item.get("add_to_universe", True)) and sym not in universe_set:
            if len(universe) < max_universe_size:
                universe.append(sym)
                universe_set.add(sym)
                added_universe.append(sym)
            else:
                # Rotate out lowest-scoring non-seed symbol (prefer evicting overweight Tech first on tie)
                evictable = [u for u in universe if u not in protected_seeds]
                if evictable:
                    def _evict_key(u: str) -> tuple[float, int]:
                        sc = scores_map.get(u, 0.0)
                        is_tech = 0 if classifications.get(u, {}).get("sector") == "Information Technology" else 1
                        return (sc, is_tech)

                    worst = min(evictable, key=_evict_key)
                    worst_score = scores_map.get(worst, 0.0)
                    new_score = float(cand_score) if isinstance(cand_score, (int, float)) else 6.0
                    if new_score > worst_score:
                        universe.remove(worst)
                        universe_set.discard(worst)
                        rotated_out.append(worst)
                        universe.append(sym)
                        universe_set.add(sym)
                        added_universe.append(sym)

    updated["outside_screening_universe"] = universe
    if scores_map:
        updated["outside_universe_scores"] = scores_map
    verify_protected_limits_unchanged(baseline, updated, allow_explicit_user_override=False)

    if added_classifications or added_universe or rotated_out or scores_map != (baseline.get("outside_universe_scores") or {}):
        save_config(updated, path)

    return {
        "added_classifications": added_classifications,
        "added_universe": added_universe,
        "rotated_out_universe": rotated_out,
        "total_universe": len(universe),
    }
