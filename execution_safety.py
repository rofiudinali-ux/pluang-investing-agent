#!/usr/bin/env python3
"""Deterministic Pluang real-money execution safety, state machine, kill switch, and audit ledger (v3.1).

Workflow enforced:
READ_ACCOUNT -> ANALYZE -> VALIDATE -> ORDER_PREVIEW -> EXPLICIT_USER_CONFIRMATION -> SUBMIT -> VERIFY_BROKER_STATUS -> RECONCILE_PORTFOLIO
"""

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
import hashlib
import json
from pathlib import Path
import re
from typing import Any

from config_v3 import CONFIG_DIR

AUDIT_LOG_PATH = CONFIG_DIR / "execution_audit.jsonl"
STATE_PATH = CONFIG_DIR / "execution_state.json"

_SECRET_PATTERNS = (
    re.compile(r"(bot[0-9]{6,}:[A-Za-z0-9_-]{20,})"),
    re.compile(r"(Bearer\s+[A-Za-z0-9._-]+)", re.IGNORECASE),
    re.compile(r"([A-Za-z0-9_-]{24,}\.[A-Za-z0-9_-]{6,}\.[A-Za-z0-9_-]{20,})"),
)


class ExecutionError(RuntimeError):
    """Base error for fail-closed execution safety blocks."""


class KillSwitchError(ExecutionError):
    """Raised when the global kill switch is active."""


class ExecutionState(str, Enum):
    READ_ACCOUNT = "READ_ACCOUNT"
    ANALYZE = "ANALYZE"
    VALIDATE = "VALIDATE"
    ORDER_PREVIEW = "ORDER_PREVIEW"
    EXPLICIT_USER_CONFIRMATION = "EXPLICIT_USER_CONFIRMATION"
    SUBMIT = "SUBMIT"
    VERIFY_BROKER_STATUS = "VERIFY_BROKER_STATUS"
    RECONCILE_PORTFOLIO = "RECONCILE_PORTFOLIO"


ALLOWED_WORKFLOW_ORDER = [s.value for s in ExecutionState]

US_ORDER_TYPES = {"MARKET", "LIMIT", "STOP", "STOP_LIMIT", "OCO"}
IDX_ORDER_TYPES = {"LIMIT"}
TERMINAL_BROKER_STATUSES = {"FILLED", "CANCELLED", "EXPIRED", "REJECTED", "DRY_RUN"}


def redact_sensitive(obj: Any) -> Any:
    """Recursively strip credentials/tokens from audit payloads before persistence or logging."""
    if isinstance(obj, dict):
        cleaned: dict[str, Any] = {}
        for k, v in obj.items():
            kl = str(k).lower()
            if any(tok in kl for tok in ("token", "secret", "password", "authorization", "api_key", "cookie")):
                cleaned[k] = "[REDACTED]"
            else:
                cleaned[k] = redact_sensitive(v)
        return cleaned
    if isinstance(obj, list):
        return [redact_sensitive(x) for x in obj]
    if isinstance(obj, str):
        out = obj
        for pat in _SECRET_PATTERNS:
            out = pat.sub("[REDACTED]", out)
        return out
    return obj


def _parse_iso_ts(ts: str | datetime) -> datetime:
    if isinstance(ts, datetime):
        return ts if ts.tzinfo is not None else ts.replace(tzinfo=timezone.utc)
    s = str(ts).strip().replace("Z", "+00:00")
    dt = datetime.fromisoformat(s)
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def is_kill_switch_active(cfg: dict[str, Any], state_path: Path = STATE_PATH) -> bool:
    """Return True if global kill switch is enabled in config or persisted runtime state."""
    if bool(cfg.get("execution_safety", {}).get("kill_switch_active", False)):
        return True
    if state_path.exists():
        try:
            st = json.loads(state_path.read_text(encoding="utf-8"))
            return bool(st.get("kill_switch_active", False))
        except Exception:
            return True  # Fail closed if state file is corrupted
    return False


def set_kill_switch(active: bool, reason: str = "", state_path: Path = STATE_PATH) -> dict[str, Any]:
    """Activate or reset global kill switch on disk with owner-only permissions."""
    state = load_execution_state(state_path)
    state["kill_switch_active"] = bool(active)
    state["kill_switch_updated_at"] = datetime.now(timezone.utc).isoformat()
    state["kill_switch_reason"] = reason.strip()
    save_execution_state(state, state_path)
    return state


def load_execution_state(state_path: Path = STATE_PATH) -> dict[str, Any]:
    """Load persisted execution state (open locks, ambiguous timeouts, reconciliation status)."""
    if not state_path.exists():
        return {
            "kill_switch_active": False,
            "in_flight_orders": {},
            "ambiguous_orders": {},
            "order_history": {},
            "reconciled": True,
            "reconciliation_note": "",
        }
    return json.loads(state_path.read_text(encoding="utf-8"))


def save_execution_state(state: dict[str, Any], state_path: Path = STATE_PATH) -> None:
    """Persist execution state safely with chmod 600."""
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(json.dumps(redact_sensitive(state), indent=2) + "\n", encoding="utf-8")
    state_path.chmod(0o600)


def record_audit_event(event_type: str, payload: dict[str, Any], log_path: Path = AUDIT_LOG_PATH) -> dict[str, Any]:
    """Append an immutable redacted audit entry to execution_audit.jsonl."""
    entry = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "event_type": event_type,
        "payload": redact_sensitive(payload),
    }
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry) + "\n")
    log_path.chmod(0o600)
    return entry


@dataclass
class OrderIntent:
    symbol: str
    exchange: str  # "US" / "NASDAQ" / "NYSE" or "IDX"
    side: str  # "BUY" or "SELL"
    order_type: str  # "MARKET", "LIMIT", "STOP", "STOP_LIMIT", "OCO"
    quantity: float | None = None
    amount_usd: float | None = None
    lots: int | None = None
    limit_price: float | None = None
    stop_price: float | None = None
    take_profit: float | None = None
    stop_loss: float | None = None
    time_in_force: str = "GOOD_TILL_MARKET_CLOSE"
    trading_hours: str = "REGULAR_HOURS"
    quoted_reference_price: float = 0.0
    quoted_total_value: float = 0.0
    quote_timestamp: str = ""
    quote_ref_id: str | None = None
    account_data_timestamp: str = ""
    market_data_timestamp: str = ""
    is_fractional: bool = False
    is_suspended: bool = False
    available_buying_power_usd: float | None = None
    available_buying_power_idr: float | None = None
    available_sellable_qty: float | None = None
    expected_ticks_size: float | None = None
    limit_price_band: tuple[float, float] | None = None
    lot_band: tuple[int, int, int] | None = None  # (min, max, step)

    def normalized_market(self) -> str:
        ex = self.exchange.upper().strip()
        return "IDX" if ex in ("IDX", "JK", "IDX_STOCK") else "US"

    def binding_fingerprint(self) -> str:
        """Compute canonical hash over exact confirmed order terms to catch silent mutations."""
        payload = {
            "symbol": self.symbol.upper().strip(),
            "exchange": self.exchange.upper().strip(),
            "side": self.side.upper().strip(),
            "order_type": self.order_type.upper().strip(),
            "quantity": self.quantity,
            "amount_usd": self.amount_usd,
            "lots": self.lots,
            "limit_price": self.limit_price,
            "stop_price": self.stop_price,
            "take_profit": self.take_profit,
            "stop_loss": self.stop_loss,
            "time_in_force": self.time_in_force.upper().strip(),
            "trading_hours": self.trading_hours.upper().strip(),
            "quoted_reference_price": round(float(self.quoted_reference_price), 6),
        }
        return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()


def validate_pluang_instrument_rules(intent: OrderIntent, cfg: dict[str, Any]) -> dict[str, Any]:
    """Validate order terms against actual Pluang US (PALN) and IDX MCP schema constraints."""
    errors: list[str] = []
    warnings: list[str] = []
    market = intent.normalized_market()
    side = intent.side.upper().strip()
    otype = intent.order_type.upper().strip()
    tif = intent.time_in_force.upper().strip()
    hours = intent.trading_hours.upper().strip()

    if intent.is_suspended:
        errors.append(f"{intent.symbol} is marked suspended/halted; trading blocked")
    if side not in ("BUY", "SELL"):
        errors.append(f"Invalid side '{intent.side}' (must be BUY or SELL)")

    if market == "US":
        if otype not in US_ORDER_TYPES:
            errors.append(f"Unsupported US order type '{otype}'")
        if otype == "OCO" and side != "SELL":
            errors.append("Pluang US OCO bracket is SELL-only (use BUY with stop_loss/take_profit instead)")
        if (intent.stop_loss is not None or intent.take_profit is not None) and side != "BUY":
            errors.append("US stop_loss/take_profit legs apply to BUY orders only (use OCO for SELL)")
        if intent.stop_loss is not None and intent.take_profit is not None:
            if float(intent.take_profit) < float(intent.stop_loss) + 0.01:
                errors.append("take_profit must be at least $0.01 above stop_loss")
        if intent.amount_usd is not None and intent.quantity is not None:
            errors.append("Cannot supply both quantity and amount_usd simultaneously")
        if intent.amount_usd is not None and (side != "BUY" or otype != "MARKET"):
            errors.append("US dollar amount sizing is permitted for MARKET BUY only")
        if hours != "REGULAR_HOURS" and otype != "LIMIT":
            errors.append("Pluang US extended-hours trading permits LIMIT orders only")
        if tif not in ("GOOD_TILL_MARKET_CLOSE", "GOOD_TILL_CANCEL"):
            errors.append(f"Invalid US time_in_force '{tif}'")
        is_frac = intent.is_fractional or (
            intent.quantity is not None and abs(float(intent.quantity) - round(float(intent.quantity))) > 1e-8
        )
        if is_frac and tif == "GOOD_TILL_CANCEL" and not cfg.get("execution_safety", {}).get("fractional_gtc_allowed", False):
            errors.append("Pluang forbids GOOD_TILL_CANCEL orders with fractional US share quantities")
        if otype in ("LIMIT", "STOP_LIMIT", "OCO") and (intent.limit_price is None or intent.limit_price <= 0):
            errors.append(f"{otype} requires positive limit_price")
        if otype in ("STOP", "STOP_LIMIT", "OCO") and (intent.stop_price is None or intent.stop_price <= 0):
            errors.append(f"{otype} requires positive stop_price")
        if otype == "OCO" and intent.limit_price and intent.stop_price and intent.limit_price <= intent.stop_price:
            errors.append("OCO take-profit limit_price must be strictly above stop_price")
        if intent.quantity is not None and float(intent.quantity) <= 0:
            errors.append("US quantity must be positive")
        if intent.amount_usd is not None and float(intent.amount_usd) <= 0:
            errors.append("US amount_usd must be positive")
        if side == "BUY" and intent.available_buying_power_usd is not None:
            spend_needed = float(intent.amount_usd if intent.amount_usd is not None else intent.quoted_total_value)
            if spend_needed > float(intent.available_buying_power_usd) + 1e-6:
                errors.append(
                    f"Order cost (${spend_needed:.2f}) exceeds spendable US buying power (${intent.available_buying_power_usd:.2f})"
                )
        if side == "SELL" and intent.available_sellable_qty is not None and intent.quantity is not None:
            if float(intent.quantity) > float(intent.available_sellable_qty) + 1e-8:
                errors.append(
                    f"Sell quantity ({intent.quantity}) exceeds sellable quantityAvailableForSale ({intent.available_sellable_qty})"
                )
        warnings.append(
            "US PALN derivative contract via PT PG Berjangka / KBI / Alpaca: no shareholder voting rights; 15% dividend WHT (non-leveraged)."
        )
        if otype == "MARKET":
            warnings.append("US MARKET order executes at market open/prevailing price; final fill price may differ from quoted reference.")

    else:  # IDX
        if otype not in IDX_ORDER_TYPES:
            errors.append("Pluang Agentic Trading IDX orders are LIMIT-only (Market/GTC not available via agent)")
        if tif not in ("DAY", "SESSION"):
            errors.append("IDX agent orders support DAY or SESSION validity only (no GTC)")
        if intent.stop_loss is not None or intent.take_profit is not None:
            errors.append("Pluang Agentic Trading does not support SL/TP legs on IDX orders")
        if intent.lots is None or int(intent.lots) < 1:
            errors.append("IDX orders require integer lots >= 1 (1 lot = 100 shares)")
        if intent.limit_price is None or float(intent.limit_price) <= 0:
            errors.append("IDX LIMIT order requires positive limit_price in whole IDR")
        if intent.limit_price is not None and intent.expected_ticks_size:
            rem = float(intent.limit_price) % float(intent.expected_ticks_size)
            if rem > 1e-6 and abs(rem - float(intent.expected_ticks_size)) > 1e-6:
                errors.append(f"IDX limit_price ({intent.limit_price}) violates tick size {intent.expected_ticks_size}")
        if intent.limit_price is not None and intent.limit_price_band is not None:
            lo_p, hi_p = intent.limit_price_band
            if not (lo_p <= float(intent.limit_price) <= hi_p):
                errors.append(f"IDX limit_price ({intent.limit_price}) outside ARB/ARA daily band [{lo_p}, {hi_p}]")
        if intent.lots is not None and intent.lot_band is not None:
            min_l, max_l, step_l = intent.lot_band
            if not (min_l <= int(intent.lots) <= max_l) or (int(intent.lots) - min_l) % max(1, step_l) != 0:
                errors.append(f"IDX lots ({intent.lots}) outside allowed band [{min_l}, {max_l}] step {step_l}")
        if side == "SELL" and intent.available_sellable_qty is not None and intent.lots is not None:
            if int(intent.lots) > float(intent.available_sellable_qty):
                errors.append(f"IDX sell lots ({intent.lots}) exceed balance.availableLot ({intent.available_sellable_qty})")
        if side == "BUY" and intent.available_buying_power_idr is not None and intent.lots is not None and intent.limit_price is not None:
            est_idr = float(intent.quoted_total_value) if intent.quoted_total_value > 0 else (int(intent.lots) * 100 * float(intent.limit_price))
            if est_idr > float(intent.available_buying_power_idr) + 1e-6:
                errors.append(
                    f"IDX buy cost (Rp{est_idr:,.0f}) exceeds RDN spendable IDR balance (Rp{intent.available_buying_power_idr:,.0f}); Pluang does not auto-convert USD/IDR wallets into RDN."
                )
        warnings.append("IDX agent orders require capturing placement refId immediately; portfolio history never displays IDX cancelId.")

    return {
        "valid": len(errors) == 0,
        "market": market,
        "errors": errors,
        "warnings": warnings,
    }


@dataclass
class ApprovalRecord:
    approval_id: str
    intent_fingerprint: str
    symbol: str
    exchange: str
    side: str
    order_type: str
    quantity: float | None
    amount_usd: float | None
    lots: int | None
    limit_price: float | None
    stop_price: float | None
    time_in_force: str
    quoted_reference_price: float
    quote_timestamp: str
    approved_at: str
    user_confirmed: bool
    confirmation_text: str


@dataclass
class BrokerSubmitResult:
    outcome: str  # "FILLED", "PARTIALLY_FILLED", "PENDING", "REJECTED", "EXPIRED", "CANCELLED", "AMBIGUOUS_TIMEOUT", "DRY_RUN"
    order_id: str | None = None
    ref_id: str | None = None
    filled_qty: float = 0.0
    avg_fill_price: float | None = None
    raw_message: str = ""


class ExecutionSafetyController:
    """Stateful execution controller enforcing Pluang v3.1 pre-trade, approval, submission, and reconciliation gates."""

    def __init__(
        self,
        cfg: dict[str, Any],
        mode: str | None = None,
        state_path: Path = STATE_PATH,
        audit_path: Path = AUDIT_LOG_PATH,
    ) -> None:
        self.cfg = cfg
        default_mode = str(cfg.get("execution_safety", {}).get("default_mode", "READ_ONLY")).upper().strip()
        self.mode = (mode or default_mode).upper().strip()
        if self.mode not in ("READ_ONLY", "DRY_RUN", "LIVE_CONFIRMED_ONLY"):
            raise ExecutionError(f"Unsupported execution mode: {self.mode}")
        self.state_path = state_path
        self.audit_path = audit_path

    def _assert_not_killed(self) -> None:
        if is_kill_switch_active(self.cfg, self.state_path):
            raise KillSwitchError("Global execution kill switch is ACTIVE; all order submissions are blocked.")

    def check_freshness(
        self,
        intent: OrderIntent,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """Fail closed if quote, market data, or account data is missing or stale."""
        now_dt = now or datetime.now(timezone.utc)
        safety = self.cfg.get("execution_safety", {})
        market = intent.normalized_market()
        quote_ttl = int(safety.get("idx_quote_max_age_seconds" if market == "IDX" else "us_quote_max_age_seconds", 120))
        data_ttl = int(safety.get("market_data_max_age_seconds", 300))

        reasons: list[str] = []
        for field_name, ts_val, ttl in (
            ("quote_timestamp", intent.quote_timestamp, quote_ttl),
            ("market_data_timestamp", intent.market_data_timestamp, data_ttl),
            ("account_data_timestamp", intent.account_data_timestamp, data_ttl),
        ):
            if not ts_val:
                reasons.append(f"Missing {field_name}; stale/unverified data blocks execution")
                continue
            age = (now_dt - _parse_iso_ts(ts_val)).total_seconds()
            if age < -30:
                reasons.append(f"Invalid future {field_name}")
            elif age > ttl:
                reasons.append(f"Stale {field_name}: age {int(age)}s > max {ttl}s")

        if intent.quoted_reference_price <= 0:
            reasons.append("Quoted reference price must be positive")
        return {"fresh": len(reasons) == 0, "reasons": reasons}

    def create_order_preview(
        self,
        intent: OrderIntent,
        rationale: str,
        portfolio_impact_summary: str,
        checklist_summary: dict[str, Any],
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """Execute READ_ACCOUNT/ANALYZE/VALIDATE/ORDER_PREVIEW checks without submitting any order."""
        self._assert_not_killed()
        state = load_execution_state(self.state_path)
        if not state.get("reconciled", True) and self.cfg.get("execution_safety", {}).get(
            "require_live_account_reconciliation", True
        ):
            raise ExecutionError(
                f"Account state unreconciled ({state.get('reconciliation_note', 'mismatch')}); reconcile before trading."
            )

        sym = intent.symbol.upper().strip()
        if sym in state.get("ambiguous_orders", {}):
            raise ExecutionError(
                f"Ambiguous prior order exists for {sym} ({state['ambiguous_orders'][sym].get('client_order_key')}); "
                "verify broker status before creating a new order."
            )

        freshness = self.check_freshness(intent, now=now)
        rules = validate_pluang_instrument_rules(intent, self.cfg)
        errors = list(freshness["reasons"]) + list(rules["errors"])
        if not rationale.strip():
            errors.append("Missing investment rationale")
        if not portfolio_impact_summary.strip():
            errors.append("Missing portfolio impact summary")
        if not checklist_summary:
            errors.append("Missing checklist pass/fail summary")

        preview = {
            "state": ExecutionState.ORDER_PREVIEW.value,
            "authorized_to_confirm": len(errors) == 0,
            "mode": self.mode,
            "symbol": sym,
            "exchange": intent.exchange,
            "market": rules["market"],
            "side": intent.side.upper().strip(),
            "order_type": intent.order_type.upper().strip(),
            "quantity": intent.quantity,
            "amount_usd": intent.amount_usd,
            "lots": intent.lots,
            "limit_price": intent.limit_price,
            "stop_price": intent.stop_price,
            "time_in_force": intent.time_in_force,
            "quoted_reference_price": intent.quoted_reference_price,
            "quoted_total_value": intent.quoted_total_value,
            "intent_fingerprint": intent.binding_fingerprint(),
            "errors": errors,
            "warnings": rules["warnings"],
        }
        record_audit_event("ORDER_PREVIEW", preview, self.audit_path)
        return preview

    def build_approval(
        self,
        intent: OrderIntent,
        user_confirmed: bool,
        confirmation_text: str = "",
        now: datetime | None = None,
    ) -> ApprovalRecord:
        """Bind explicit user approval strictly to exact order terms & quote timestamp."""
        if not user_confirmed:
            raise ExecutionError("Explicit user confirmation is required before order approval.")
        if not confirmation_text.strip():
            raise ExecutionError("Confirmation must explicitly specify the confirmed order terms.")
        ts = (now or datetime.now(timezone.utc)).isoformat()
        fp = intent.binding_fingerprint()
        aid = hashlib.sha256(f"{fp}:{ts}".encode("utf-8")).hexdigest()[:16]
        rec = ApprovalRecord(
            approval_id=aid,
            intent_fingerprint=fp,
            symbol=intent.symbol.upper().strip(),
            exchange=intent.exchange.upper().strip(),
            side=intent.side.upper().strip(),
            order_type=intent.order_type.upper().strip(),
            quantity=intent.quantity,
            amount_usd=intent.amount_usd,
            lots=intent.lots,
            limit_price=intent.limit_price,
            stop_price=intent.stop_price,
            time_in_force=intent.time_in_force.upper().strip(),
            quoted_reference_price=float(intent.quoted_reference_price),
            quote_timestamp=intent.quote_timestamp,
            approved_at=ts,
            user_confirmed=True,
            confirmation_text=confirmation_text.strip(),
        )
        record_audit_event(
            "EXPLICIT_USER_CONFIRMATION",
            {"approval_id": aid, "symbol": rec.symbol, "side": rec.side, "fingerprint": fp},
            self.audit_path,
        )
        return rec

    def validate_before_submit(
        self,
        intent: OrderIntent,
        approval: ApprovalRecord | None,
        live_reference_price: float,
        client_order_key: str,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """Re-verify kill switch, approval binding, quote tolerance, freshness, and duplicate locks."""
        self._assert_not_killed()
        if self.mode == "READ_ONLY":
            raise ExecutionError("System is in READ_ONLY mode; live order submission is disabled.")
        if approval is None or not approval.user_confirmed:
            raise ExecutionError("Order submission blocked: missing explicit user confirmation.")
        if intent.binding_fingerprint() != approval.intent_fingerprint:
            raise ExecutionError("Approval invalidated: order parameters changed after user confirmation.")

        freshness = self.check_freshness(intent, now=now)
        if not freshness["fresh"]:
            raise ExecutionError(f"Approval invalidated due to stale/missing data: {'; '.join(freshness['reasons'])}")

        rules = validate_pluang_instrument_rules(intent, self.cfg)
        if not rules["valid"]:
            raise ExecutionError(f"Instrument validation failed: {'; '.join(rules['errors'])}")

        tol_pct = float(self.cfg.get("execution_safety", {}).get("quote_tolerance_pct", 0.5))
        if live_reference_price <= 0:
            raise ExecutionError("Live reference price must be positive")
        drift_pct = abs((live_reference_price - approval.quoted_reference_price) / approval.quoted_reference_price) * 100.0
        if drift_pct > tol_pct:
            raise ExecutionError(
                f"Quote drifted {drift_pct:.2f}% (>${tol_pct:.2f}% tolerance); re-quote and re-confirm required."
            )

        state = load_execution_state(self.state_path)
        sym = intent.symbol.upper().strip()
        if client_order_key in state.get("order_history", {}) or client_order_key in state.get("in_flight_orders", {}):
            raise ExecutionError(f"Duplicate order prevented: client_order_key '{client_order_key}' already exists.")
        if sym in state.get("ambiguous_orders", {}):
            raise ExecutionError(
                f"Ambiguous timeout lock active for {sym}; verify broker transaction history before any new submission."
            )

        return {"ready": True, "drift_pct": round(drift_pct, 4), "mode": self.mode}

    def submit_with_guard(
        self,
        intent: OrderIntent,
        approval: ApprovalRecord | None,
        live_reference_price: float,
        client_order_key: str,
        broker_submit_fn: Any = None,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """Submit order via injected broker adapter (or dry-run) with idempotency lock & ambiguous-timeout guard."""
        check = self.validate_before_submit(intent, approval, live_reference_price, client_order_key, now=now)
        state = load_execution_state(self.state_path)
        sym = intent.symbol.upper().strip()
        now_iso = (now or datetime.now(timezone.utc)).isoformat()

        if self.mode == "DRY_RUN":
            dry_res = BrokerSubmitResult(
                outcome="DRY_RUN",
                raw_message="Dry-run simulation: no real order sent to Pluang.",
            )
            record_audit_event(
                "SUBMIT_DRY_RUN",
                {"client_order_key": client_order_key, "symbol": sym, "drift_pct": check["drift_pct"]},
                self.audit_path,
            )
            return {"state": ExecutionState.SUBMIT.value, "dry_run": True, "result": dry_res.__dict__}

        if broker_submit_fn is None:
            raise ExecutionError("LIVE_CONFIRMED_ONLY submission requires a broker_submit_fn adapter.")

        state["in_flight_orders"][client_order_key] = {
            "symbol": sym,
            "fingerprint": intent.binding_fingerprint(),
            "submitted_at": now_iso,
        }
        save_execution_state(state, self.state_path)

        try:
            broker_res: BrokerSubmitResult = broker_submit_fn(intent)
        except Exception as err:
            # Ambiguous failure / network timeout: lock symbol & block retry!
            state = load_execution_state(self.state_path)
            state["in_flight_orders"].pop(client_order_key, None)
            state["ambiguous_orders"][sym] = {
                "client_order_key": client_order_key,
                "error": redact_sensitive(str(err)),
                "locked_at": now_iso,
            }
            state["reconciled"] = False
            state["reconciliation_note"] = f"Ambiguous timeout on {sym}; verify broker history before clearing."
            save_execution_state(state, self.state_path)
            record_audit_event(
                "SUBMIT_AMBIGUOUS_LOCKED",
                {"client_order_key": client_order_key, "symbol": sym, "error": str(err)},
                self.audit_path,
            )
            raise ExecutionError(
                f"Ambiguous broker error on {sym}: {err}. Retry BLOCKED; inspect broker transaction history first."
            ) from err

        state = load_execution_state(self.state_path)
        state["in_flight_orders"].pop(client_order_key, None)
        outcome = str(broker_res.outcome).upper().strip()
        if outcome == "AMBIGUOUS_TIMEOUT":
            state["ambiguous_orders"][sym] = {
                "client_order_key": client_order_key,
                "order_id": broker_res.order_id,
                "locked_at": now_iso,
            }
            state["reconciled"] = False
            state["reconciliation_note"] = f"AMBIGUOUS_TIMEOUT for {sym}; do not retry without broker verification."
        else:
            state["order_history"][client_order_key] = {
                "symbol": sym,
                "outcome": outcome,
                "order_id": broker_res.order_id,
                "ref_id": broker_res.ref_id,
                "filled_qty": broker_res.filled_qty,
                "avg_fill_price": broker_res.avg_fill_price,
                "updated_at": now_iso,
            }
        save_execution_state(state, self.state_path)
        record_audit_event(
            "SUBMIT_RESULT",
            {
                "client_order_key": client_order_key,
                "symbol": sym,
                "outcome": outcome,
                "order_id": broker_res.order_id,
                "ref_id": broker_res.ref_id,
                "filled_qty": broker_res.filled_qty,
                "avg_fill_price": broker_res.avg_fill_price,
            },
            self.audit_path,
        )
        return {
            "state": ExecutionState.VERIFY_BROKER_STATUS.value,
            "dry_run": False,
            "is_settled_fill": outcome == "FILLED",
            "result": broker_res.__dict__,
        }

    def verify_broker_status(
        self,
        symbol: str,
        client_order_key: str,
        broker_history_rows: list[dict[str, Any]],
        expected_order_id: str | None = None,
    ) -> dict[str, Any]:
        """Resolve pending or ambiguous orders against authoritative broker history."""
        sym = symbol.upper().strip()
        state = load_execution_state(self.state_path)
        matches = [
            r
            for r in broker_history_rows
            if str(r.get("assetSymbol", r.get("symbol", ""))).upper().strip() == sym
            and (expected_order_id is None or str(r.get("orderId", r.get("cancelId", r.get("refId", "")))) == str(expected_order_id))
        ]
        if not matches:
            return {
                "found": False,
                "symbol": sym,
                "status": "NOT_FOUND_CONTACT_SUPPORT",
                "lock_cleared": False,
                "message": "Order not found in recent broker rows; do NOT auto-retry.",
            }

        row = matches[0]
        status = str(row.get("status", "UNKNOWN")).upper().strip()
        state["ambiguous_orders"].pop(sym, None)
        state["order_history"][client_order_key] = {
            "symbol": sym,
            "outcome": status,
            "order_id": row.get("orderId") or expected_order_id,
            "cancel_id": row.get("cancelId"),
            "verified_at": datetime.now(timezone.utc).isoformat(),
        }
        save_execution_state(state, self.state_path)
        record_audit_event("VERIFY_BROKER_STATUS", {"symbol": sym, "status": status}, self.audit_path)
        return {
            "found": True,
            "symbol": sym,
            "status": status,
            "is_open_order": bool(row.get("isOpenOrder", False)),
            "lock_cleared": True,
        }

    def authorize_cancel(
        self,
        symbol: str,
        market: str,
        user_confirmed_cancel: bool,
        cancel_id: str | None = None,
        placement_ref_id: str | None = None,
    ) -> dict[str, Any]:
        """Enforce separate explicit user confirmation and Pluang US/IDX handle verification for cancellations."""
        self._assert_not_killed()
        if self.mode == "READ_ONLY":
            raise ExecutionError("System is in READ_ONLY mode; cancellation blocked.")
        if not user_confirmed_cancel:
            raise ExecutionError("Separate explicit user confirmation is required to cancel any real order.")
        mkt = market.upper().strip()
        if mkt == "IDX":
            if not placement_ref_id:
                raise ExecutionError(
                    "IDX order cannot be cancelled via MCP without placement refId; instruct user to cancel in Pluang app."
                )
            handle = {"type": "ref_id", "value": placement_ref_id}
        else:
            if not cancel_id or not str(cancel_id).isdigit():
                raise ExecutionError("US cancel requires numeric cancelId from an open portfolio_get_transaction_history row.")
            handle = {"type": "cancel_id", "value": str(cancel_id)}
        record_audit_event("CANCEL_AUTHORIZED", {"symbol": symbol.upper(), "market": mkt, "handle": handle}, self.audit_path)
        return {"authorized": True, "symbol": symbol.upper(), "market": mkt, "handle": handle}

    def reconcile_portfolio(
        self,
        expected_positions: dict[str, float],
        broker_positions: dict[str, float],
        expected_cash_usd: float,
        broker_cash_usd: float,
        cash_tolerance_usd: float = 0.50,
        qty_tolerance: float = 1e-4,
    ) -> dict[str, Any]:
        """Verify local expectations match authoritative broker positions & cash; freeze execution on mismatch."""
        mismatches: list[str] = []
        all_syms = set(expected_positions) | set(broker_positions)
        for sym in sorted(all_syms):
            exp_q = float(expected_positions.get(sym, 0.0))
            brk_q = float(broker_positions.get(sym, 0.0))
            if abs(exp_q - brk_q) > qty_tolerance:
                mismatches.append(f"{sym}: expected qty {exp_q:.6f}, broker {brk_q:.6f}")

        if abs(float(expected_cash_usd) - float(broker_cash_usd)) > cash_tolerance_usd:
            mismatches.append(f"Cash USD: expected ${expected_cash_usd:.2f}, broker ${broker_cash_usd:.2f}")

        state = load_execution_state(self.state_path)
        reconciled = len(mismatches) == 0
        state["reconciled"] = reconciled
        state["reconciliation_note"] = "; ".join(mismatches)
        save_execution_state(state, self.state_path)
        record_audit_event("RECONCILE_PORTFOLIO", {"reconciled": reconciled, "mismatches": mismatches}, self.audit_path)
        return {"reconciled": reconciled, "mismatches": mismatches}
