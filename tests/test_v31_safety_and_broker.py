#!/usr/bin/env python3
"""Comprehensive v3.1 mock-broker execution safety, provenance, stress-test, and research tests."""

import copy
from datetime import date, datetime, timezone
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from config_v3 import ConfigValidationError, DEFAULT_CONFIG, verify_protected_limits_unchanged
from equity_research import (
    FinancialMetricPoint,
    StockEvaluationInput,
    estimate_five_year_scenarios,
    rank_competing_opportunities,
    score_and_classify_stock,
    validate_data_provenance,
)
from execution_safety import (
    BrokerSubmitResult,
    ExecutionError,
    ExecutionSafetyController,
    KillSwitchError,
    OrderIntent,
    redact_sensitive,
    set_kill_switch,
    validate_pluang_instrument_rules,
)
from performance import compare_with_benchmarks, compute_return_attribution
from portfolio_engine import (
    analyze_portfolio_allocation,
    calculate_pluang_transaction_costs,
    evaluate_pre_trade_impact,
    run_portfolio_stress_tests,
)
from swing_journal import audit_open_stops, compute_swing_statistics
from tg_common import redact_tokens


class _MockPluangBroker:
    def __init__(self, outcomes: list[BrokerSubmitResult | Exception]) -> None:
        self._outcomes = list(outcomes)
        self.calls: list[OrderIntent] = []

    def submit(self, intent: OrderIntent) -> BrokerSubmitResult:
        self.calls.append(intent)
        nxt = self._outcomes.pop(0)
        if isinstance(nxt, Exception):
            raise nxt
        return nxt


class TestExecutionSafetyAndMockBroker(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self.tmp.name)
        self.state_path = self.tmp_dir / "exec_state.json"
        self.audit_path = self.tmp_dir / "exec_audit.jsonl"
        self.cfg = copy.deepcopy(DEFAULT_CONFIG)
        self.now = datetime(2026, 11, 30, 18, 0, tzinfo=timezone.utc)
        self.ts_fresh = "2026-11-30T17:59:30+00:00"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _us_intent(self, **overrides: object) -> OrderIntent:
        base = {
            "symbol": "MDT",
            "exchange": "US",
            "side": "BUY",
            "order_type": "LIMIT",
            "quantity": 1.0,
            "limit_price": 95.25,
            "time_in_force": "GOOD_TILL_CANCEL",
            "trading_hours": "REGULAR_HOURS",
            "quoted_reference_price": 95.25,
            "quoted_total_value": 95.60,
            "quote_timestamp": self.ts_fresh,
            "account_data_timestamp": self.ts_fresh,
            "market_data_timestamp": self.ts_fresh,
            "available_buying_power_usd": 200.0,
        }
        base.update(overrides)
        return OrderIntent(**base)  # type: ignore[arg-type]

    def test_read_only_default_blocks_submit_and_dry_run_never_calls_broker(self) -> None:
        ro = ExecutionSafetyController(self.cfg, state_path=self.state_path, audit_path=self.audit_path)
        self.assertEqual(ro.mode, "READ_ONLY")
        intent = self._us_intent()
        approval = ro.build_approval(intent, True, "Confirmed MDT BUY 1 sh LIMIT $95.25 GTC", now=self.now)
        with self.assertRaises(ExecutionError):
            ro.submit_with_guard(intent, approval, 95.25, "k-1", now=self.now)

        dry = ExecutionSafetyController(self.cfg, mode="DRY_RUN", state_path=self.state_path, audit_path=self.audit_path)
        broker = _MockPluangBroker([])
        res = dry.submit_with_guard(intent, approval, 95.25, "k-dry", broker_submit_fn=broker.submit, now=self.now)
        self.assertTrue(res["dry_run"])
        self.assertEqual(len(broker.calls), 0)

    def test_stale_quote_drift_and_param_mutation_invalidate_approval(self) -> None:
        ctrl = ExecutionSafetyController(self.cfg, mode="LIVE_CONFIRMED_ONLY", state_path=self.state_path, audit_path=self.audit_path)
        intent = self._us_intent()
        approval = ctrl.build_approval(intent, True, "Confirm MDT 1 sh LIMIT $95.25", now=self.now)

        # Quote drift > 0.5% tolerance
        with self.assertRaises(ExecutionError):
            ctrl.validate_before_submit(intent, approval, live_reference_price=96.50, client_order_key="k-drift", now=self.now)

        # Parameter changed after confirmation
        mutated = self._us_intent(quantity=2.0)
        with self.assertRaises(ExecutionError):
            ctrl.validate_before_submit(mutated, approval, live_reference_price=95.25, client_order_key="k-mut", now=self.now)

        # Stale quote (>120s)
        stale_intent = self._us_intent(quote_timestamp="2026-11-30T17:55:00+00:00")
        stale_app = ctrl.build_approval(stale_intent, True, "Confirm stale", now=self.now)
        with self.assertRaises(ExecutionError):
            ctrl.validate_before_submit(stale_intent, stale_app, live_reference_price=95.25, client_order_key="k-stale", now=self.now)

    def test_duplicate_submission_blocked_and_partial_fill_handling(self) -> None:
        ctrl = ExecutionSafetyController(self.cfg, mode="LIVE_CONFIRMED_ONLY", state_path=self.state_path, audit_path=self.audit_path)
        intent = self._us_intent()
        approval = ctrl.build_approval(intent, True, "Confirm MDT 1 sh LIMIT $95.25", now=self.now)
        broker = _MockPluangBroker([
            BrokerSubmitResult(outcome="PARTIALLY_FILLED", order_id="1001", filled_qty=0.5, avg_fill_price=95.20),
        ])
        out = ctrl.submit_with_guard(intent, approval, 95.25, "uniq-001", broker_submit_fn=broker.submit, now=self.now)
        self.assertFalse(out["is_settled_fill"])
        self.assertEqual(out["result"]["outcome"], "PARTIALLY_FILLED")

        # Retrying same key MUST fail cleanly
        with self.assertRaises(ExecutionError):
            ctrl.submit_with_guard(intent, approval, 95.25, "uniq-001", broker_submit_fn=broker.submit, now=self.now)

    def test_rejected_expired_cancelled_and_pending_outcomes(self) -> None:
        ctrl = ExecutionSafetyController(self.cfg, mode="LIVE_CONFIRMED_ONLY", state_path=self.state_path, audit_path=self.audit_path)
        for idx, outcome in enumerate(("REJECTED", "EXPIRED", "CANCELLED", "PENDING")):
            intent = self._us_intent(quantity=float(idx + 1))
            app = ctrl.build_approval(intent, True, f"Confirm {outcome}", now=self.now)
            broker = _MockPluangBroker([BrokerSubmitResult(outcome=outcome, order_id=f"ORD-{idx}")])
            res = ctrl.submit_with_guard(intent, app, 95.25, f"status-{outcome}", broker_submit_fn=broker.submit, now=self.now)
            self.assertFalse(res["is_settled_fill"])
            self.assertEqual(res["result"]["outcome"], outcome)

    def test_network_timeout_locks_retry_until_broker_verified(self) -> None:
        ctrl = ExecutionSafetyController(self.cfg, mode="LIVE_CONFIRMED_ONLY", state_path=self.state_path, audit_path=self.audit_path)
        intent = self._us_intent()
        approval = ctrl.build_approval(intent, True, "Confirm MDT 1 sh", now=self.now)
        broker = _MockPluangBroker([TimeoutError("504 Gateway Timeout")])

        with self.assertRaises(ExecutionError):
            ctrl.submit_with_guard(intent, approval, 95.25, "timeout-1", broker_submit_fn=broker.submit, now=self.now)

        # Second attempt MUST be blocked due to ambiguous timeout lock + unreconciled state
        with self.assertRaises(ExecutionError):
            ctrl.submit_with_guard(intent, approval, 95.25, "timeout-2", broker_submit_fn=broker.submit, now=self.now)

        # Verify against broker history resolves the ambiguous order
        ver = ctrl.verify_broker_status(
            "MDT",
            "timeout-1",
            [{"assetSymbol": "MDT", "orderId": "ORD-99", "status": "Filled", "isOpenOrder": False}],
            expected_order_id="ORD-99",
        )
        self.assertTrue(ver["found"])
        self.assertTrue(ver["lock_cleared"])

    def test_kill_switch_and_reconciliation_mismatch_freeze_execution(self) -> None:
        ctrl = ExecutionSafetyController(self.cfg, mode="LIVE_CONFIRMED_ONLY", state_path=self.state_path, audit_path=self.audit_path)
        set_kill_switch(True, "Emergency manual halt", state_path=self.state_path)
        intent = self._us_intent()
        with self.assertRaises(KillSwitchError):
            ctrl.create_order_preview(intent, "Valid rationale", "Impact OK", {"quality": "PASS"}, now=self.now)

        set_kill_switch(False, "Cleared", state_path=self.state_path)
        rec = ctrl.reconcile_portfolio({"MDT": 1.0}, {"MDT": 0.5}, expected_cash_usd=100.0, broker_cash_usd=100.0)
        self.assertFalse(rec["reconciled"])
        with self.assertRaises(ExecutionError):
            ctrl.create_order_preview(intent, "Valid rationale", "Impact OK", {"quality": "PASS"}, now=self.now)

    def test_fractional_gtc_suspended_and_idx_constraints_enforced(self) -> None:
        # Fractional US GTC disallowed
        frac_gtc = validate_pluang_instrument_rules(self._us_intent(quantity=0.25, time_in_force="GOOD_TILL_CANCEL"), self.cfg)
        self.assertFalse(frac_gtc["valid"])

        # Suspended stock blocked
        susp = validate_pluang_instrument_rules(self._us_intent(is_suspended=True), self.cfg)
        self.assertFalse(susp["valid"])

        # IDX invalid tick, out of band, Market attempt blocked
        idx_bad = validate_pluang_instrument_rules(
            OrderIntent(
                symbol="BBCA",
                exchange="IDX",
                side="BUY",
                order_type="MARKET",
                lots=5,
                limit_price=9812,
                time_in_force="GOOD_TILL_CANCEL",
                expected_ticks_size=25,
                limit_price_band=(8000, 11000),
                lot_band=(1, 1000, 1),
                available_buying_power_idr=0.0,
            ),
            self.cfg,
        )
        self.assertFalse(idx_bad["valid"])
        self.assertGreaterEqual(len(idx_bad["errors"]), 4)

        # Cancel requires separate confirmation and placement refId for IDX
        ctrl = ExecutionSafetyController(self.cfg, mode="LIVE_CONFIRMED_ONLY", state_path=self.state_path, audit_path=self.audit_path)
        with self.assertRaises(ExecutionError):
            ctrl.authorize_cancel("BBCA", "IDX", user_confirmed_cancel=True, placement_ref_id=None)
        ok_us = ctrl.authorize_cancel("MDT", "US", user_confirmed_cancel=True, cancel_id="90881234")
        self.assertTrue(ok_us["authorized"])

    def test_secret_redaction_and_config_tamper_protection(self) -> None:
        clean = redact_sensitive({"TELEGRAM_BOT_TOKEN": "123456:ABCdef", "msg": "err bot123456:ABCDEFGH_12345678901234"})
        self.assertEqual(clean["TELEGRAM_BOT_TOKEN"], "[REDACTED]")
        self.assertNotIn("ABCDEFGH", clean["msg"])
        self.assertNotIn("ABCDEFGH", redact_tokens("https://api.telegram.org/bot123456:ABCDEFGH_12345678901234/sendMessage"))

        tampered = copy.deepcopy(self.cfg)
        tampered["risk_limits"]["max_open_swing_risk_pct"] = 10.0
        with self.assertRaises(ConfigValidationError):
            verify_protected_limits_unchanged(self.cfg, tampered, allow_explicit_user_override=False)


class TestPortfolioRiskStressCostsAndResearch(unittest.TestCase):
    def setUp(self) -> None:
        self.cfg = copy.deepcopy(DEFAULT_CONFIG)

    def test_pluang_transaction_costs_and_pre_trade_blocks(self) -> None:
        us_buy_usd = calculate_pluang_transaction_costs("US", "BUY", 100.0, uses_idr_conversion=False, cfg=self.cfg)
        us_buy_idr = calculate_pluang_transaction_costs("US", "BUY", 100.0, uses_idr_conversion=True, cfg=self.cfg)
        self.assertGreater(us_buy_idr["total_cost_usd"], us_buy_usd["total_cost_usd"])
        idx_buy = calculate_pluang_transaction_costs("IDX", "BUY", 100.0, cfg=self.cfg)
        self.assertEqual(idx_buy["total_cost_pct"], 0.15)

        holdings = [{"symbol": "NVDA", "value_usd": 450.0}, {"symbol": "XOM", "value_usd": 350.0}]
        # Default hard_purchase_block_at_cap=False: warns clearly on pro-forma IT/AI excess without blocking trade
        warned = evaluate_pre_trade_impact(
            holdings, 200.0, "AVGO", 50.0, "BUY", "core", "Information Technology", ["ai", "semiconductors"], self.cfg
        )
        self.assertTrue(warned["allowed"])
        self.assertGreater(len(warned["warnings"]), 0)

        # Opt-in hard_purchase_block_at_cap=True still blocks excess if explicitly enabled
        strict_cfg = copy.deepcopy(self.cfg)
        strict_cfg["allocation_controls"]["hard_purchase_block_at_cap"] = True
        blocked = evaluate_pre_trade_impact(
            holdings, 200.0, "AVGO", 50.0, "BUY", "core", "Information Technology", ["ai", "semiconductors"], strict_cfg
        )
        self.assertFalse(blocked["allowed"])

        # Buying Health Care diversifier MDT (0% weight) -> ALLOWED with zero cap warnings
        allowed = evaluate_pre_trade_impact(
            holdings, 200.0, "MDT", 50.0, "BUY", "core", "Health Care", ["medtech"], self.cfg
        )
        self.assertTrue(allowed["allowed"])
        self.assertEqual(allowed["warnings"], [])

        # Threshold tiers & stress tests
        alloc = analyze_portfolio_allocation(holdings, 200.0, self.cfg, usd_to_idr_rate=18500.0)
        self.assertEqual(alloc["threshold_controls"]["hard_purchase_blocks"], [])
        self.assertGreater(len(alloc["threshold_controls"]["cap_warnings"]), 0)
        stress = run_portfolio_stress_tests(holdings, 200.0, 18500.0, self.cfg)
        self.assertIn("tech_ai_selloff_35", stress["scenarios"])
        self.assertIn("usd_idr_shock_neg15", stress["scenarios"])
        self.assertIn("NEVER automatic liquidation", stress["policy_note"])

    def test_provenance_qualitative_override_and_opportunity_ranking(self) -> None:
        prov = validate_data_provenance(
            [
                FinancialMetricPoint("FCF", 26e9, "sec-edgar", "FY2025", "2026-11-01", "USD", False, "2026-11-30T20:00Z"),
                FinancialMetricPoint("FwdEPS", None, "yahoo_finance", "FY2027E", "2026-11-29", "USD", True, "2026-11-30T20:00Z"),
            ],
            now=datetime(2026, 11, 30, 20, 0, tzinfo=timezone.utc),
        )
        self.assertTrue(prov["fail_closed_execution_block"])
        self.assertEqual(prov["missing_data"], ["FwdEPS"])

        jpm = score_and_classify_stock(
            StockEvaluationInput(
                symbol="JPM",
                sector="Financials",
                current_price=324.0,
                roe_pct=17.0,
                price_to_book=1.8,
                forward_pe=13.0,
                moat_strength=8.5,
                management_capital_allocation=8.5,
                growth_durability=6.5,
                expected_5y_base_cagr_pct=11.0,
                diversification_benefit=8.5,
                downside_resilience=7.0,
            )
        )
        self.assertEqual(jpm["sector_bucket"], "financials")
        self.assertIn("High-quality", jpm["watchlist_classification"])

        flagged = score_and_classify_stock(
            StockEvaluationInput(
                symbol="BADCO",
                sector="Technology",
                current_price=50.0,
                roic_pct=25.0,
                gross_margin_pct=75.0,
                forward_pe=12.0,
                moat_strength=8.0,
                qualitative_risk_flags=["accounting_irregularity"],
            )
        )
        self.assertTrue(flagged["qualitative_override_applied"])
        self.assertLessEqual(flagged["final_score"], 3.9)
        self.assertEqual(flagged["watchlist_classification"], "Fundamentally deteriorating business")

        sc = estimate_five_year_scenarios(100.0, 3.0, 10.0, 16.0, {"base": "10% EPS growth"})
        self.assertFalse(sc["guaranteed"])
        self.assertGreater(sc["bull"]["illustrative_value_per_share"], sc["base"]["illustrative_value_per_share"])

        rank = rank_competing_opportunities([jpm, flagged], [jpm])
        self.assertEqual(rank["best_candidate"]["symbol"], "JPM")

    def test_swing_stop_audit_regime_and_benchmark_alignment(self) -> None:
        closed = [
            {"entry_price": 100.0, "exit_price": 115.0, "shares": 1.0, "fees_usd": 0.5, "market_regime": "bull", "used_partial_target1_scale_out": True},
            {"entry_price": 100.0, "exit_price": 92.0, "shares": 1.0, "fees_usd": 0.5, "market_regime": "bear", "used_partial_target1_scale_out": False},
        ]
        open_t = [
            {
                "symbol": "XOM",
                "shares": 0.2148,
                "stop_loss": 154.0,
                "stop_time_in_force": "GOOD_TILL_CANCEL",
                "broker_stop_status": "UNVERIFIED",
                "market": "US",
            }
        ]
        stats = compute_swing_statistics(closed, open_t, as_of_date="2026-11-30")
        self.assertIn("bull", stats["by_market_regime"])
        self.assertFalse(stats["open_stop_audit"][0]["stop_protected"])
        self.assertGreaterEqual(len(audit_open_stops(open_t, "2026-11-30")[0]["issues"]), 2)

        # Benchmark date skew > 5 days marks not comparable
        cmp_skew = compare_with_benchmarks(
            [("2026-10-20", 1000.0), ("2026-11-30", 1050.0)],
            [("2026-10-30", 100.0), ("2026-11-30", 102.0)],
            None,
            {"us_equities": 1.0, "id_equities": 0.0, "cash": 0.0},
            as_of=date(2026, 11, 30),
        )
        self.assertFalse(cmp_skew["horizons"]["1M"]["comparable"])
        self.assertIsNone(cmp_skew["horizons"]["1M"]["outperformance_vs_blended_pct"])

        attr = compute_return_attribution(10.0, -5.0, 2.0, 1.0, 0.5)
        self.assertEqual(attr["net_total_gain_usd"], 5.5)

    def test_sync_screened_universe_candidates_preserves_protected_limits(self) -> None:
        from config_v3 import (
            compute_protected_policy_hash,
            load_config,
            save_config,
            sync_screened_universe_candidates,
        )

        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "portfolio_config.json"
            base = load_config(cfg_path, create_if_missing=True)
            base_hash = compute_protected_policy_hash(base)

            res = sync_screened_universe_candidates(
                [
                    {
                        "symbol": "META",
                        "tier": "core",
                        "sector": "Communication Services",
                        "themes": ["ai", "digital_ads"],
                        "currency": "USD",
                        "score": 7.5,
                        "add_to_universe": True,
                    },
                    {
                        "symbol": "SPY",
                        "tier": "etf",
                        "sector": "Broad Market ETF",
                        "themes": ["us_large_cap"],
                        "currency": "USD",
                        "add_to_universe": True,
                    },
                    {
                        "symbol": "NVDA",
                        "tier": "swing",  # Existing core NVDA must NOT be overwritten
                        "sector": "Other",
                        "themes": [],
                        "currency": "USD",
                        "add_to_universe": False,
                    },
                ],
                path=cfg_path,
            )
            self.assertEqual(res["added_classifications"], ["META"])
            self.assertEqual(res["added_universe"], ["META"])

            reloaded = load_config(cfg_path, create_if_missing=False)
            self.assertEqual(compute_protected_policy_hash(reloaded), base_hash)
            self.assertIn("META", reloaded["outside_screening_universe"])
            self.assertNotIn("SPY", reloaded["outside_screening_universe"])
            self.assertEqual(reloaded["classifications"]["NVDA"]["tier"], "core")

            # Score-based rotation at cap keeps seeds intact and replaces lowest non-seed entry
            res2 = sync_screened_universe_candidates(
                [
                    {"symbol": "LOW1", "tier": "swing", "sector": "Information Technology", "score": 6.1, "add_to_universe": True},
                    {"symbol": "HIGH1", "tier": "core", "sector": "Health Care", "score": 9.2, "add_to_universe": True},
                ],
                path=cfg_path,
                max_universe_size=len(reloaded["outside_screening_universe"]) + 1,
            )
            self.assertEqual(res2["rotated_out_universe"], ["LOW1"])
            final_cfg = load_config(cfg_path, create_if_missing=False)
            self.assertIn("HIGH1", final_cfg["outside_screening_universe"])
            self.assertNotIn("LOW1", final_cfg["outside_screening_universe"])

    def test_evaluate_holding_deterioration_two_quarter_rule(self) -> None:
        from equity_research import evaluate_holding_deterioration

        # Newest-first 7 quarters: YoY rev slows from +20% -> +10% -> +2% AND op margin compresses 28% -> 24% -> 20%
        deteriorating_q = [
            {"period": "Q0", "revenue": 102.0, "operating_income": 20.4, "free_cashflow": 15.0, "shares": 100.0},
            {"period": "Q1", "revenue": 110.0, "operating_income": 26.4, "free_cashflow": 16.0, "shares": 100.0},
            {"period": "Q2", "revenue": 120.0, "operating_income": 33.6, "free_cashflow": 20.0, "shares": 100.0},
            {"period": "Q3", "revenue": 100.0, "operating_income": 28.0, "free_cashflow": 18.0, "shares": 100.0},
            {"period": "Q4", "revenue": 100.0, "operating_income": 28.0, "free_cashflow": 18.0, "shares": 100.0},
            {"period": "Q5", "revenue": 100.0, "operating_income": 28.0, "free_cashflow": 18.0, "shares": 100.0},
            {"period": "Q6", "revenue": 100.0, "operating_income": 28.0, "free_cashflow": 18.0, "shares": 100.0},
        ]
        res_bad = evaluate_holding_deterioration("DECAY", deteriorating_q, info={"returnOnEquity": 0.14}, sector="Information Technology")
        self.assertEqual(res_bad["status"], "THESIS_REVIEW_REQUIRED")
        self.assertTrue(res_bad["two_quarter_rule_triggered"])

        # Healthy compounder: accelerating revenue + expanding margin
        healthy_q = [
            {"period": "Q0", "revenue": 125.0, "operating_income": 37.5, "free_cashflow": 30.0, "shares": 98.0},
            {"period": "Q1", "revenue": 118.0, "operating_income": 34.0, "free_cashflow": 28.0, "shares": 99.0},
            {"period": "Q2", "revenue": 112.0, "operating_income": 31.0, "free_cashflow": 25.0, "shares": 99.5},
            {"period": "Q3", "revenue": 105.0, "operating_income": 29.0, "free_cashflow": 22.0, "shares": 100.0},
            {"period": "Q4", "revenue": 100.0, "operating_income": 27.0, "free_cashflow": 20.0, "shares": 100.0},
            {"period": "Q5", "revenue": 100.0, "operating_income": 27.0, "free_cashflow": 20.0, "shares": 100.0},
            {"period": "Q6", "revenue": 100.0, "operating_income": 27.0, "free_cashflow": 20.0, "shares": 100.0},
        ]
        res_ok = evaluate_holding_deterioration("COMPOUND", healthy_q, info={"returnOnEquity": 0.25, "freeCashflow": 100.0}, sector="Health Care")
        self.assertEqual(res_ok["status"], "OK")
        self.assertFalse(res_ok["two_quarter_rule_triggered"])

    def test_backup_state_excludes_secrets_and_round_trips(self) -> None:
        from backup_state import backup_non_secret_state, restore_non_secret_state

        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "cfg"
            bak = Path(tmp) / "bak"
            rest = Path(tmp) / "restored"
            src.mkdir()
            (src / "portfolio_config.json").write_text('{"version": "3.1", "allow_etfs": false}\n', encoding="utf-8")
            (src / "watchlist.json").write_text('{"triggers": []}\n', encoding="utf-8")
            (src / "telegram.env").write_text("TELEGRAM_BOT_TOKEN=secret123\nTELEGRAM_CHAT_ID=999\n", encoding="utf-8")
            (src / "yf_info_cache.json").write_text('{"items": {}}\n', encoding="utf-8")

            b_res = backup_non_secret_state(src_dir=src, dest_dir=bak)
            self.assertEqual(set(b_res["copied"]), {"portfolio_config.json", "watchlist.json"})
            self.assertFalse((bak / "telegram.env").exists())
            self.assertFalse((bak / "yf_info_cache.json").exists())

            r_res = restore_non_secret_state(src_dir=bak, dest_dir=rest)
            self.assertEqual(set(r_res["restored"]), {"portfolio_config.json", "watchlist.json"})
            self.assertTrue((rest / "watchlist.json").exists())

    def test_v32_capital_position_tiers_and_micro_position_guidance(self) -> None:
        from portfolio_engine import analyze_portfolio_allocation, get_effective_position_tier

        self.assertEqual(get_effective_position_tier(838.0, self.cfg)["tier_label"], "<$5,000")
        self.assertEqual(get_effective_position_tier(838.0, self.cfg)["max_positions"], 10)
        self.assertEqual(get_effective_position_tier(10000.0, self.cfg)["max_positions"], 16)
        self.assertEqual(get_effective_position_tier(50000.0, self.cfg)["max_positions"], 25)

        holdings = [
            {"symbol": "GOOG", "value_usd": 200.0},
            {"symbol": "NVDA", "value_usd": 140.0},
            {"symbol": "ASML", "value_usd": 120.0},
            {"symbol": "AVGO", "value_usd": 100.0},
            {"symbol": "CRM", "value_usd": 90.0},
            {"symbol": "TSM", "value_usd": 80.0},
            {"symbol": "V", "value_usd": 60.0},
            {"symbol": "JPM", "value_usd": 50.0},
            {"symbol": "MDT", "value_usd": 45.0},
            {"symbol": "CVX", "value_usd": 40.0},
            {"symbol": "NIO", "value_usd": 10.0},
        ]
        res = analyze_portfolio_allocation(holdings, cash_usd=65.0, cfg=self.cfg)
        self.assertEqual(res["effective_position_range"], [6, 10])
        self.assertTrue(any("exceeds capital-tier target" in w for w in res["threshold_controls"]["soft_warnings"]))
        self.assertEqual(res["micro_positions"][0]["review_window_days"], 90)
        self.assertIn("Promote", res["micro_positions"][0]["action_guidance"])
        goog_breach = [b for b in res["position_breaches"] if b["symbol"] == "GOOG"][0]
        self.assertTrue(goog_breach["trim_action_needed"])
        self.assertIn("Dilute via new deposits first", goog_breach["trim_guidance"])

    def test_v32_market_aware_rr_and_fractional_swing_guards(self) -> None:
        from portfolio_engine import SwingTradePlan, calculate_swing_position_size

        # 2.2R gross/net fails US 2.5x hurdle but passes IDX 2.0x hurdle
        us_plan = SwingTradePlan(
            symbol="XOM",
            portfolio_value_usd=1000.0,
            entry_price=100.0,
            stop_loss=90.0,
            invalidation_level=88.0,
            target_1=122.0,
            trade_type="normal",
            market="US",
            beta=1.35,
            avg_daily_volume_usd=100_000_000.0,
        )
        us_res = calculate_swing_position_size(us_plan, self.cfg)
        self.assertEqual(us_res["required_min_rr"], 2.5)
        self.assertFalse(us_res["passes_min_rr"])
        self.assertTrue(us_res["is_fractional"])
        self.assertTrue(any("manual-stop cap" in w for w in us_res["warnings"]))
        self.assertTrue(any("volatility limit" in w for w in us_res["warnings"]))

        idx_plan = SwingTradePlan(
            symbol="BBCA",
            portfolio_value_usd=20000.0,
            entry_price=10.0,
            stop_loss=9.0,
            invalidation_level=8.8,
            target_1=12.2,
            trade_type="normal",
            market="IDX",
            avg_daily_volume_usd=50_000_000.0,
        )
        idx_res = calculate_swing_position_size(idx_plan, self.cfg)
        self.assertEqual(idx_res["required_min_rr"], 2.0)
        self.assertTrue(idx_res["passes_min_rr"])

    def test_v32_screener_dollar_volume_and_hard_quality_filters(self) -> None:
        import json

        from config_v3 import load_config
        from market_screener import enrich_candidate_fundamentals, rank_candidates, sync_scan_to_config

        # $600 stock trading 200k shares = $120M/d -> passes dollar-volume filter;
        # $20 stock trading 200k shares = $4M/d -> rejected (<$10M/d for Core).
        raw = {
            "garp_all_sectors": [
                {
                    "symbol": "FICO",
                    "quoteType": "EQUITY",
                    "sector": "Industrials",
                    "regularMarketPrice": 600.0,
                    "forwardPE": 25.0,
                    "fiftyDayAverage": 580.0,
                    "twoHundredDayAverage": 540.0,
                    "averageDailyVolume3Month": 200_000,
                    "marketCap": 40_000_000_000,
                },
                {
                    "symbol": "ILLIQ",
                    "quoteType": "EQUITY",
                    "sector": "Industrials",
                    "regularMarketPrice": 20.0,
                    "forwardPE": 15.0,
                    "fiftyDayAverage": 19.0,
                    "twoHundredDayAverage": 18.0,
                    "averageDailyVolume3Month": 200_000,
                    "marketCap": 10_000_000_000,
                },
            ]
        }
        ranked = rank_candidates(raw, limit_per_bucket=5)
        self.assertEqual([x["symbol"] for x in ranked["garp_all_sectors"]], ["FICO"])

        enriched_good = enrich_candidate_fundamentals(
            {"symbol": "FICO", "sector": "Industrials", "score": 6.5, "market_cap_b": 40.0},
            {
                "returnOnEquity": 0.45,
                "returnOnAssets": 0.18,
                "grossMargins": 0.78,
                "operatingMargins": 0.42,
                "revenueGrowth": 0.16,
                "freeCashflow": 1_500_000_000,
                "totalDebt": 1_800_000_000,
                "totalCash": 300_000_000,
                "ebitda": 1_700_000_000,
                "pegRatio": 1.3,
                "52WeekChange": 0.25,
                "SandP52WeekChange": 0.08,
            },
        )
        self.assertEqual(enriched_good["severe_quality_flags"], [])
        self.assertGreater(enriched_good["score"], 8.0)

        enriched_bad = enrich_candidate_fundamentals(
            {"symbol": "TRAP", "sector": "Consumer Cyclical", "score": 7.0, "market_cap_b": 10.0},
            {
                "returnOnEquity": 0.85,
                "freeCashflow": -200_000_000,
                "totalDebt": 6_000_000_000,
                "totalCash": 200_000_000,
                "ebitda": 900_000_000,
                "revenueGrowth": -0.07,
            },
        )
        self.assertIn("Negative FCF", enriched_bad["severe_quality_flags"])
        self.assertIn("High Leverage (6.44x)", enriched_bad["severe_quality_flags"])

        # sync_scan_to_config must exclude swing buckets & severe_quality_flags candidates
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "portfolio_config.json"
            cfg_path.write_text(json.dumps(self.cfg, indent=2), encoding="utf-8")
            sync_scan_to_config(
                {
                    "buckets": {
                        "curated_universe": [],
                        "garp_all_sectors": [enriched_good, enriched_bad],
                        "swing_momentum": [{"symbol": "MEME", "sector": "Industrials", "score": 9.5, "severe_quality_flags": []}],
                    }
                },
                path=cfg_path,
            )
            reloaded = load_config(cfg_path, create_if_missing=False)
            self.assertIn("FICO", reloaded["outside_screening_universe"])
            self.assertNotIn("TRAP", reloaded["outside_screening_universe"])
            self.assertNotIn("MEME", reloaded["outside_screening_universe"])

    def test_v32_idx_multifactor_scorer_beats_roe_traps(self) -> None:
        from market_screener import score_idx_candidate

        bbca_like = {
            "symbol": "BBCA",
            "name": "Bank Central Asia",
            "sector": "Financial Services",
            "price": 6175.0,
            "avg_volume_3m": 200_000_000,
            "pe_trailing": 12.5,
            "pe_forward": 12.8,
            "price_to_book": 2.68,
            "roe_pct": 21.2,
            "roa_pct": 3.7,
            "operating_margin_pct": 65.8,
            "revenue_growth_pct": 7.7,
            "earnings_growth_pct": 9.5,
            "dividend_yield_pct": 6.85,
        }
        unvr_trap = {
            "symbol": "UNVR_TRAP",
            "name": "Shrink Co",
            "sector": "Consumer Defensive",
            "price": 1665.0,
            "avg_volume_3m": 20_000_000,
            "pe_trailing": 18.0,
            "pe_forward": 17.5,
            "price_to_book": 18.0,
            "roe_pct": 102.0,
            "roa_pct": 6.0,
            "operating_margin_pct": 13.0,
            "revenue_growth_pct": -6.0,
            "earnings_growth_pct": -11.0,
            "dividend_yield_pct": 13.7,
        }
        illiquid = dict(bbca_like, symbol="ILLIQ_ID", price=500.0, avg_volume_3m=1_000_000)

        sc_bbca = score_idx_candidate(bbca_like)
        sc_trap = score_idx_candidate(unvr_trap)
        self.assertIsNotNone(sc_bbca)
        self.assertIsNone(sc_trap)
        self.assertIsNone(score_idx_candidate(illiquid))
        self.assertGreater(sc_bbca["quality_score"], 7.0)


if __name__ == "__main__":
    unittest.main()
