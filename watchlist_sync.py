#!/usr/bin/env python3
"""Safely replace 'auto' watchlist triggers while preserving all 'manual' triggers."""

import json
import sys
from pathlib import Path

WATCHLIST_PATH = Path.home() / ".config" / "pluang-agent" / "watchlist.json"


def merge_auto_triggers(existing: list[dict], new_auto: list[dict]) -> tuple[list[dict], int, int]:
    """Keep all non-'auto' (manual/legacy) triggers and merge deduplicated 'auto' triggers."""
    preserved: list[dict] = []
    manual_keys: set[tuple[str, str]] = set()
    for item in existing:
        if item.get("source") != "auto":
            entry = dict(item)
            entry.setdefault("source", "manual")
            preserved.append(entry)
            sym = str(entry.get("symbol", "")).upper()
            cond = str(entry.get("condition", "")).lower()
            if sym and cond:
                manual_keys.add((sym, cond))

    added_auto: list[dict] = []
    seen_auto: set[tuple[str, str]] = set()
    for item in new_auto:
        sym = str(item.get("symbol", "")).upper().strip()
        cond = str(item.get("condition", "")).lower().strip()
        if not sym or cond not in ("above", "below"):
            continue
        if (sym, cond) in manual_keys or (sym, cond) in seen_auto:
            continue
        price = float(item["price"])
        if price <= 0:
            continue
        entry = {
            "symbol": sym,
            "condition": cond,
            "price": round(price, 2),
            "source": "auto",
        }
        note = str(item.get("note", "")).strip()
        if note:
            entry["note"] = note
        added_auto.append(entry)
        seen_auto.add((sym, cond))

    merged = preserved + added_auto
    return merged, len(added_auto), len(preserved)


def main() -> int:
    raw = sys.stdin.read().strip()
    if not raw:
        print("Error: pass JSON list or {'triggers': [...]} on stdin.", file=sys.stderr)
        return 1
    payload = json.loads(raw)
    new_auto = payload.get("triggers", payload) if isinstance(payload, dict) else payload
    if not isinstance(new_auto, list):
        print("Error: input JSON must be a list or object with 'triggers' list.", file=sys.stderr)
        return 1

    if WATCHLIST_PATH.exists():
        current = json.loads(WATCHLIST_PATH.read_text(encoding="utf-8")).get("triggers", [])
    else:
        WATCHLIST_PATH.parent.mkdir(parents=True, exist_ok=True)
        current = []

    merged, auto_count, manual_count = merge_auto_triggers(current, new_auto)
    WATCHLIST_PATH.write_text(json.dumps({"triggers": merged}, indent=2) + "\n", encoding="utf-8")
    WATCHLIST_PATH.chmod(0o600)
    print(f"Watchlist synced: {auto_count} auto, {manual_count} manual preserved.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
