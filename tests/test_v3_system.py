#!/usr/bin/env python3
"""Automated test suite for Pluang Long-Term Wealth Compounding & Trading System v3.0."""

import copy
from datetime import date
import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from config_v3 import ConfigValidationError, DEFAULT_CONFIG, validate_config
from dashboard import build_dashboard_report, format_dashboard_telegram
from market_screener import format_scan_telegram, rank_candidates
from performance import (
    calculate_cagr,
    calculate_drawdown_and_volatility,
    calculate_time_weighted_return,
    calculate_xirr,
    compare_with_benchmarks,
)
from portfolio_engine import (
    RiskCalculationError,
    SwingTradePlan,
    TradeSafetyCheck,
    analyze_portfolio_allocation,
    calculate_swing_position_size,
    check_earnings_blackout,
    compute_correlation_matrix,
    convert_currency,
    decompose_fx_return,
    validate_recommendation_decision,
    validate_trade_proposal,
)
from swing_journal import compute_swing_statistics
from tg_common import markdown_to_telegram_html
from watchlist_sync import merge_auto_triggers


class TestConfigValidation(unittest.TestCase):
    def test_default_config_valid(self) -> None:
        cfg = validate_config(copy.deepcopy(DEFAULT_CONFIG))
        self.assertEqual(sum(cfg["allocation_targets"].values()), 100.0)

    def test_rejects_targets_not_summing_to_100(self) -> None:
        bad = copy.deepcopy(DEFAULT_CONFIG)
        bad["allocation_targets"]["cash"] = 20.0
        with self.assertRaises(ConfigValidationError):
            validate_config(bad)

    def test_rejects_target_outside_range(self) -> None:
        bad = copy.deepcopy(DEFAULT_CONFIG)
        bad["allocation_ranges"]["core"] = [55.0, 60.0]
        with self.assertRaises(ConfigValidationError):
            validate_config(bad)

    def test_rejects_invalid_risk_hierarchy(self) -> None:
        bad = copy.deepcopy(DEFAULT_CONFIG)
        bad["risk_limits"]["swing_risk_speculative_pct"] = 1.0  # > normal 0.5%
        with self.assertRaises(ConfigValidationError):
            validate_config(bad)

    def test_rejects_invalid_benchmark_weights(self) -> None:
        bad = copy.deepcopy(DEFAULT_CONFIG)
        bad["benchmarks"]["blended_weights"]["cash"] = 0.5
        with self.assertRaises(ConfigValidationError):
            validate_config(bad)


class TestAllocationAndConcentration(unittest.TestCase):
    def test_default_no_etf_targets_reconcile(self) -> None:
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        self.assertFalse(cfg["allow_etfs"])
        self.assertEqual(cfg["allocation_targets"], {"core": 80.0, "etf": 0.0, "swing": 10.0, "cash": 10.0})
        res = analyze_portfolio_allocation(
            [{"symbol": "NVDA", "value_usd": 800.0}, {"symbol": "JPM", "value_usd": 100.0}],
            cash_usd=100.0,
            cfg=cfg,
        )
        self.assertEqual(res["allocation_pcts"], {"core": 80.0, "etf": 0.0, "swing": 10.0, "cash": 10.0})

    def test_allocation_reconciliation_and_alias_combining(self) -> None:
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg["allow_etfs"] = True
        cfg["allocation_targets"] = {"core": 65.0, "etf": 15.0, "swing": 10.0, "cash": 10.0}
        cfg["allocation_ranges"] = {"core": [55.0, 75.0], "etf": [10.0, 25.0], "swing": [5.0, 15.0], "cash": [3.0, 15.0]}
        cfg["position_caps"]["etf_max_pct"] = 25.0
        cfg["etf_lookthrough"] = {
            "SPY": {
                "themes": {"ai": 0.30, "semiconductors": 0.12},
                "holdings": {"NVDA": 0.07, "MSFT": 0.06},
            }
        }
        holdings = [
            {"symbol": "NVDA", "value_usd": 300.0},
            {"symbol": "GOOG", "value_usd": 150.0},
            {"symbol": "GOOGL", "value_usd": 100.0},
            {"symbol": "CEG", "value_usd": 100.0},
            {"symbol": "VRT", "value_usd": 100.0},
            {"symbol": "SPY", "value_usd": 150.0},
        ]
        res = analyze_portfolio_allocation(holdings, cash_usd=100.0, cfg=cfg, usd_to_idr_rate=18500.0)
        self.assertEqual(res["total_portfolio_usd"], 1000.0)
        self.assertEqual(res["reconciled_sum_pct"], 100.0)
        self.assertEqual(res["allocation_pcts"], {"core": 55.0, "etf": 15.0, "swing": 20.0, "cash": 10.0})

        # Combined GOOG + GOOGL = 25% (>12% core cap and >15% trim)
        breaches = {b["symbol"]: b for b in res["position_breaches"]}
        self.assertIn("GOOG", breaches)
        self.assertEqual(breaches["GOOG"]["weight_pct"], 25.0)
        self.assertTrue(breaches["GOOG"]["trim_action_needed"])
        self.assertEqual(set(breaches["GOOG"]["components"]), {"GOOG", "GOOGL"})

        # Hidden cross-sector theme: NVDA (IT) + CEG (Utilities) + VRT (Industrials) -> data_centers
        dc = res["theme_exposure"]["data_centers"]
        self.assertTrue(dc["cross_sector"])
        self.assertEqual(dc["sectors"], ["Industrials", "Information Technology", "Utilities"])
        self.assertEqual(dc["direct_pct"], 50.0)

        # Indirect ETF overlap on NVDA (30% direct + 15%*0.07 = 1.05% indirect = 31.05%)
        overlaps = {o["symbol"]: o for o in res["etf_overlap_alerts"]}
        self.assertIn("NVDA", overlaps)
        self.assertEqual(overlaps["NVDA"]["effective_total_pct"], 31.05)

    def test_correlation_matrix_handles_short_overlap_gracefully(self) -> None:
        series = {
            "NVDA": {f"2026-11-{d:02d}": 0.01 * d for d in range(1, 15)},
            "AVGO": {f"2026-11-{d:02d}": 0.02 * d for d in range(1, 15)},
            "NEW": {"2026-11-01": 0.01, "2026-11-02": -0.02},
        }
        corr = compute_correlation_matrix(series, min_overlap=10)
        self.assertGreaterEqual(corr["matrix"]["NVDA"]["AVGO"], 0.99)
        self.assertIsNone(corr["matrix"]["NVDA"]["NEW"])
        self.assertEqual(len(corr["high_correlation_pairs"]), 1)
        self.assertTrue(any(p[1] == "NEW" for p in corr["insufficient_overlap_pairs"]))


class TestSwingSizingAndRiskLimits(unittest.TestCase):
    def test_normal_swing_sizing_and_friction(self) -> None:
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        # Normal risk 0.5% on $20,000 = $100 max loss.
        # Entry=100, Stop=90 (raw stop dist = 10), friction=0% -> 10 shares = $1,000 (5% of portfolio).
        plan = SwingTradePlan(
            symbol="JPM",
            portfolio_value_usd=20000.0,
            entry_price=100.0,
            stop_loss=90.0,
            invalidation_level=89.0,
            target_1=128.0,
            target_2=140.0,
            trade_type="normal",
            avg_daily_volume_usd=500_000_000.0,
        )
        res = calculate_swing_position_size(plan, cfg)
        self.assertEqual(res["planned_loss_usd"], 100.0)
        self.assertEqual(res["shares"], 10.0)
        self.assertEqual(res["position_size_usd"], 1000.0)
        self.assertEqual(res["reward_to_risk_net_t1"], 2.8)
        self.assertEqual(res["required_min_rr"], 2.5)
        self.assertTrue(res["passes_min_rr"])

    def test_speculative_cap_and_5pct_position_cap(self) -> None:
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        # Tight stop (entry=100, stop=99 -> 1% stop): 0.25% risk on $10,000 = $25 -> $2,500 notional (25%),
        # so 5% single-swing cap ($500 = 5 shares) MUST cap position size!
        plan = SwingTradePlan(
            symbol="TSLA",
            portfolio_value_usd=10000.0,
            entry_price=100.0,
            stop_loss=99.0,
            invalidation_level=98.5,
            target_1=103.0,
            trade_type="speculative",
            round_trip_fee_pct=0.2,
            avg_daily_volume_usd=1_000_000_000.0,
        )
        res = calculate_swing_position_size(plan, cfg)
        self.assertTrue(res["capped_by_position_limit"])
        self.assertEqual(res["position_weight_pct"], 5.0)
        self.assertLess(res["planned_loss_pct"], 0.25)

    def test_rejects_exhausted_open_risk_budget_and_bad_stop(self) -> None:
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        with self.assertRaises(RiskCalculationError):
            calculate_swing_position_size(
                SwingTradePlan("JPM", 10000.0, 100.0, 100.0, 99.0, 120.0),
                cfg,
            )
        with self.assertRaises(RiskCalculationError):
            calculate_swing_position_size(
                SwingTradePlan("JPM", 10000.0, 100.0, 95.0, 94.0, 115.0, existing_open_swing_risk_pct=2.0),
                cfg,
            )

    def test_reward_to_risk_failure_flagged(self) -> None:
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        res = calculate_swing_position_size(
            SwingTradePlan("JPM", 10000.0, 100.0, 90.0, 89.0, 115.0),  # 1.5R < 2.0R
            cfg,
        )
        self.assertFalse(res["passes_min_rr"])
        self.assertTrue(any("below required minimum" in w for w in res["warnings"]))


class TestCurrencyAndPerformance(unittest.TestCase):
    def test_currency_conversion_and_fx_decomposition(self) -> None:
        idr = convert_currency(100.0, "USD", "IDR", 18500.0)
        self.assertEqual(idr, 1_850_000.0)
        self.assertAlmostEqual(convert_currency(idr, "IDR", "USD", 18500.0), 100.0)
        with self.assertRaises(ValueError):
            convert_currency(100.0, "USD", "IDR", 0.0)

        fx = decompose_fx_return(local_return_pct=10.0, fx_change_pct=5.0)
        self.assertAlmostEqual(fx["total_idr_return_pct"], 15.5, places=3)

    def test_cagr_xirr_twr_drawdown_and_benchmarks(self) -> None:
        cagr = calculate_cagr(1000.0, 1210.0, date(2024, 1, 1), date(2025, 12, 31))
        self.assertIsNotNone(cagr)
        self.assertAlmostEqual(cagr, 0.10, delta=0.002)

        # Single negative/positive simple 1-year 20% return
        xirr = calculate_xirr([(date(2025, 1, 1), -1000.0), (date(2026, 1, 1), 1200.0)])
        self.assertIsNotNone(xirr)
        self.assertAlmostEqual(xirr, 0.20, delta=0.002)
        self.assertIsNone(calculate_xirr([(date(2025, 1, 1), -1000.0)]))

        # TWR ignores +500 external deposit made before day 2 valuation
        twr = calculate_time_weighted_return([
            {"date": "2026-01-01", "value": 1000.0, "net_cashflow": 0.0},
            {"date": "2026-02-01", "value": 1600.0, "net_cashflow": 500.0},  # (1600-500)/1000 - 1 = +10%
            {"date": "2026-03-01", "value": 1760.0, "net_cashflow": 0.0},    # 1760/1600 - 1 = +10%
        ])
        self.assertAlmostEqual(twr["twr_pct"], 21.0, places=2)

        dd = calculate_drawdown_and_volatility([
            ("2026-01-01", 100.0),
            ("2026-01-02", 120.0),
            ("2026-01-03", 90.0),
            ("2026-01-04", 108.0),
        ])
        self.assertEqual(dd["max_drawdown_pct"], 25.0)
        self.assertIsNotNone(dd["annualized_volatility_pct"])

        # Benchmark completeness check (1M complete, 1Y incomplete)
        port = [("2026-10-30", 1000.0), ("2026-11-30", 1050.0)]
        us_b = [("2026-10-30", 100.0), ("2026-11-30", 102.0)]
        cmp_res = compare_with_benchmarks(
            port,
            us_b,
            None,
            {"us_equities": 1.0, "id_equities": 0.0, "cash": 0.0},
            as_of=date(2026, 11, 30),
        )
        self.assertTrue(cmp_res["horizons"]["1M"]["comparable"])
        self.assertEqual(cmp_res["horizons"]["1M"]["outperformance_vs_blended_pct"], 3.0)
        self.assertFalse(cmp_res["horizons"]["1Y"]["comparable"])
        self.assertIsNone(cmp_res["horizons"]["1Y"]["outperformance_vs_blended_pct"])


class TestBlackoutJournalSafetyAndFormatting(unittest.TestCase):
    def test_earnings_blackout_trading_days(self) -> None:
        # Monday Nov 30 -> Monday Dec 7 is 5 trading days (Dec 1,2,3,4,7) => inside 5-day blackout
        b1 = check_earnings_blackout(date(2026, 11, 30), date(2026, 12, 7), blackout_trading_days=5)
        self.assertTrue(b1["in_blackout"])
        self.assertEqual(b1["trading_days_until_earnings"], 5)

        # With a holiday on Dec 3, Dec 7 is 4 trading days away; Dec 8 is 5 trading days away; Dec 9 is clear (6)
        b2 = check_earnings_blackout(
            date(2026, 11, 30),
            date(2026, 12, 9),
            blackout_trading_days=5,
            holidays={date(2026, 12, 3)},
        )
        self.assertFalse(b2["in_blackout"])
        self.assertEqual(b2["trading_days_until_earnings"], 6)

        b_unk = check_earnings_blackout(date(2026, 11, 30), None)
        self.assertEqual(b_unk["status"], "UNKNOWN")
        self.assertIsNone(b_unk["in_blackout"])

    def test_swing_expectancy_and_scaling_gate(self) -> None:
        closed = [
            {"entry_price": 100.0, "exit_price": 120.0, "shares": 1.0, "fees_usd": 1.0},  # +19
            {"entry_price": 100.0, "exit_price": 120.0, "shares": 1.0, "fees_usd": 1.0},  # +19
            {"entry_price": 100.0, "exit_price": 90.0, "shares": 1.0, "fees_usd": 1.0},   # -11
        ]
        stats = compute_swing_statistics(closed, min_trades_for_scale=50)
        self.assertEqual(stats["completed_trades"], 3)
        self.assertAlmostEqual(stats["win_rate_pct"], 66.67, places=2)
        self.assertAlmostEqual(stats["expectancy_usd"], 9.0, places=2)
        self.assertEqual(stats["total_trading_costs_usd"], 3.0)
        self.assertFalse(stats["scaling_gate"]["eligible_to_increase_allocation"])

    def test_trade_confirmation_and_strong_buy_guard(self) -> None:
        dec_blocked = validate_recommendation_decision("STRONG BUY", missing_critical_data=["Free Cash Flow", "ROIC"])
        self.assertFalse(dec_blocked["approved"])
        self.assertEqual(dec_blocked["effective_decision"], "WATCHLIST")

        unconfirmed = validate_trade_proposal(
            TradeSafetyCheck(
                rationale="Quality compounder at 18x FCF",
                portfolio_impact="Cash 10% -> 7%",
                sizing_and_risk="Tranche 1 (2% weight)",
                itemized_quote={"symbol": "GOOG", "total": 100.0},
                checklist_summary={"quality": "PASS"},
                explicit_user_confirmation=False,
            )
        )
        self.assertFalse(unconfirmed["authorized"])
        self.assertIn("Missing explicit user confirmation", unconfirmed["missing_requirements"][0])

        confirmed = validate_trade_proposal(
            TradeSafetyCheck(
                rationale="Quality compounder at 18x FCF",
                portfolio_impact="Cash 10% -> 7%",
                sizing_and_risk="Tranche 1 (2% weight)",
                itemized_quote={"symbol": "GOOG", "total": 100.0},
                checklist_summary={"quality": "PASS"},
                explicit_user_confirmation=True,
            )
        )
        self.assertTrue(confirmed["authorized"])

    def test_dashboard_and_telegram_helpers(self) -> None:
        rep = build_dashboard_report(
            holdings=[{"symbol": "NVDA", "value_usd": 900.0}],
            cash_usd=100.0,
            usd_to_idr_rate=18500.0,
            snapshots=[],
            cashflows=[],
            journal_data={"open_trades": [], "closed_trades": []},
        )
        txt = format_dashboard_telegram(rep)
        self.assertIn("Portfolio Dashboard (v3.2)", txt)
        html_out = markdown_to_telegram_html(txt)
        self.assertIn("<b>Portfolio Dashboard (v3.2)</b>", html_out)

        merged, auto_c, man_c = merge_auto_triggers(
            [{"symbol": "AAPL", "condition": "below", "price": 200.0, "source": "manual"}],
            [{"symbol": "AAPL", "condition": "below", "price": 210.0}],
        )
        self.assertEqual((auto_c, man_c), (0, 1))
        self.assertEqual(merged[0]["price"], 200.0)

    def test_market_screener_filters_etfs_penny_and_held(self) -> None:
        now_ms = 1_800_000_000_000.0
        recent_ms = now_ms - (90 * 86_400_000.0)
        old_ms = now_ms - (1000 * 86_400_000.0)
        raw = {
            "garp_all_sectors": [
                {"symbol": "SPY", "quoteType": "ETF", "regularMarketPrice": 700.0},
                {"symbol": "PENNY", "quoteType": "EQUITY", "regularMarketPrice": 2.5},
                {"symbol": "GOOG", "quoteType": "EQUITY", "regularMarketPrice": 280.0},
                {
                    "symbol": "UNP",
                    "quoteType": "EQUITY",
                    "sector": "Industrials",
                    "regularMarketPrice": 298.0,
                    "forwardPE": 20.5,
                    "fiftyDayAverage": 290.0,
                    "twoHundredDayAverage": 275.0,
                    "averageDailyVolume3Month": 2_000_000,
                    "marketCap": 175_000_000_000,
                },
            ],
            "new_listing": [
                {
                    "symbol": "OLDCO",
                    "quoteType": "EQUITY",
                    "regularMarketPrice": 50.0,
                    "firstTradeDateMilliseconds": old_ms,
                },
                {
                    "symbol": "NEWIPO",
                    "quoteType": "EQUITY",
                    "regularMarketPrice": 25.0,
                    "forwardPE": 18.0,
                    "firstTradeDateMilliseconds": recent_ms,
                    "averageDailyVolume3Month": 3_000_000,
                },
            ],
        }
        ranked = rank_candidates(raw, exclude_symbols={"GOOG"}, limit_per_bucket=5, now_ms=now_ms)
        self.assertEqual([x["symbol"] for x in ranked["garp_all_sectors"]], ["UNP"])
        self.assertEqual([x["symbol"] for x in ranked["new_listing"]], ["NEWIPO"])
        self.assertTrue(ranked["new_listing"][0]["is_recent_ipo"])

        msg = format_scan_telegram({
            "raw_quotes_evaluated": 6,
            "shortlist_symbols": ["UNP", "NEWIPO"],
            "buckets": ranked,
        })
        self.assertIn("UNP", msg)
        self.assertIn("NEWIPO", msg)

    def test_market_screener_enrichment_diversity_cap_and_pullbacks(self) -> None:
        from market_screener import enrich_candidate_fundamentals

        now_ms = 1_800_000_000_000.0
        raw = {
            "curated_universe": [
                {
                    "symbol": "MDT",
                    "quoteType": "EQUITY",
                    "sector": "Healthcare",
                    "regularMarketPrice": 94.74,
                    "forwardPE": 15.0,
                    "fiftyDayAverage": 95.0,
                    "twoHundredDayAverage": 88.0,
                    "averageDailyVolume3Month": 6_000_000,
                    "marketCap": 120_000_000_000,
                }
            ],
            "garp_all_sectors": [
                {
                    "symbol": "TECH1",
                    "quoteType": "EQUITY",
                    "sector": "Technology",
                    "regularMarketPrice": 200.0,
                    "forwardPE": 18.0,
                    "fiftyDayAverage": 195.0,
                    "twoHundredDayAverage": 175.0,
                    "averageDailyVolume3Month": 5_000_000,
                    "marketCap": 200_000_000_000,
                },
                {
                    "symbol": "TECH2",
                    "quoteType": "EQUITY",
                    "sector": "Technology",
                    "regularMarketPrice": 150.0,
                    "forwardPE": 19.0,
                    "fiftyDayAverage": 148.0,
                    "twoHundredDayAverage": 135.0,
                    "averageDailyVolume3Month": 4_000_000,
                    "marketCap": 180_000_000_000,
                },
                {
                    "symbol": "TECH3",
                    "quoteType": "EQUITY",
                    "sector": "Technology",
                    "regularMarketPrice": 120.0,
                    "forwardPE": 20.0,
                    "fiftyDayAverage": 118.0,
                    "twoHundredDayAverage": 108.0,
                    "averageDailyVolume3Month": 3_000_000,
                    "marketCap": 160_000_000_000,
                },
                {
                    "symbol": "HC1",
                    "quoteType": "EQUITY",
                    "sector": "Healthcare",
                    "regularMarketPrice": 110.0,
                    "forwardPE": 16.0,
                    "fiftyDayAverage": 109.0,
                    "twoHundredDayAverage": 100.0,
                    "averageDailyVolume3Month": 2_000_000,
                    "marketCap": 90_000_000_000,
                },
            ],
            "swing_pullbacks": [
                {
                    "symbol": "MDT",  # Curated symbols still allowed in discovery unless seen_discovery
                    "quoteType": "EQUITY",
                    "sector": "Healthcare",
                    "regularMarketPrice": 94.74,
                    "regularMarketChangePercent": -0.7,
                    "forwardPE": 15.0,
                    "fiftyDayAverage": 95.0,
                    "twoHundredDayAverage": 88.0,
                    "averageDailyVolume3Month": 6_000_000,
                    "marketCap": 120_000_000_000,
                }
            ],
        }
        ranked = rank_candidates(
            raw,
            exclude_symbols=set(),
            limit_per_bucket=3,
            now_ms=now_ms,
            portfolio_sector_weights={"Information Technology": 62.0},
        )
        # Overweight Tech capped at max 2 so Healthcare diversifier enters top 3
        garp_syms = [x["symbol"] for x in ranked["garp_all_sectors"]]
        self.assertEqual(len(garp_syms), 3)
        self.assertIn("HC1", garp_syms)
        self.assertEqual(sum(1 for s in garp_syms if s.startswith("TECH")), 2)

        # Stage-2 enrichment penalizes negative FCF + high leverage + flags earnings blackout
        now_s = 1_796_133_600.0
        bad = enrich_candidate_fundamentals(
            {"symbol": "BAD", "score": 6.0, "market_cap_b": 10.0},
            {
                "returnOnEquity": -0.05,
                "freeCashflow": -500_000_000,
                "totalDebt": 10_000_000_000,
                "totalCash": 500_000_000,
                "ebitda": 1_500_000_000,
                "revenueGrowth": -0.08,
                "earningsTimestamp": now_s + 2 * 86400,
            },
            now_ts=now_s,
        )
        self.assertTrue(bad["earnings_blackout"])
        self.assertLess(bad["score"], 3.0)
        self.assertTrue(any("Negative FCF" in f for f in bad["quality_flags"]))


if __name__ == "__main__":
    unittest.main()
