#!/usr/bin/env python3
"""Backup and restore non-secret portfolio state between ~/.config/pluang-agent and repo state_backup/."""

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import sys

from config_v3 import CONFIG_DIR
from execution_safety import redact_sensitive

REPO_DIR = Path(__file__).resolve().parent
DEFAULT_BACKUP_DIR = REPO_DIR / "state_backup"

# Explicit allowlist of non-secret state files safe for private Git backup
SAFE_STATE_FILES = (
    "portfolio_config.json",
    "watchlist.json",
    "swing_journal.json",
    "portfolio_snapshots.json",
    "cashflows.json",
    "alert_state.json",
    "execution_state.json",
    "execution_audit.jsonl",
)


def backup_non_secret_state(
    src_dir: Path = CONFIG_DIR,
    dest_dir: Path = DEFAULT_BACKUP_DIR,
) -> dict[str, list[str]]:
    """Copy allowlisted portfolio ledger JSON/JSONL files to dest_dir with secret redaction verified."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    copied: list[str] = []
    skipped_missing: list[str] = []

    for name in SAFE_STATE_FILES:
        src = src_dir / name
        if not src.exists():
            skipped_missing.append(name)
            continue

        raw_text = src.read_text(encoding="utf-8")
        if name.endswith(".json"):
            parsed = json.loads(raw_text)
            sanitized = redact_sensitive(parsed)
            out_text = json.dumps(sanitized, indent=2) + "\n"
        elif name.endswith(".jsonl"):
            lines = []
            for line in raw_text.splitlines():
                line_s = line.strip()
                if not line_s:
                    continue
                lines.append(json.dumps(redact_sensitive(json.loads(line_s))))
            out_text = ("\n".join(lines) + "\n") if lines else ""
        else:
            out_text = redact_sensitive(raw_text)

        dst = dest_dir / name
        dst.write_text(out_text, encoding="utf-8")
        dst.chmod(0o600)
        copied.append(name)

    return {"copied": copied, "skipped_missing": skipped_missing}


def restore_non_secret_state(
    src_dir: Path = DEFAULT_BACKUP_DIR,
    dest_dir: Path = CONFIG_DIR,
    force: bool = False,
) -> dict[str, list[str]]:
    """Restore non-secret state files from state_backup/ into ~/.config/pluang-agent/ cleanly."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest_dir.chmod(0o700)
    restored: list[str] = []
    skipped_existing: list[str] = []

    for name in SAFE_STATE_FILES:
        src = src_dir / name
        if not src.exists():
            continue
        dst = dest_dir / name
        if dst.exists() and not force:
            skipped_existing.append(name)
            continue
        dst.write_text(src.read_text(encoding="utf-8"), encoding="utf-8")
        dst.chmod(0o600)
        restored.append(name)

    return {"restored": restored, "skipped_existing": skipped_existing}


def git_commit_and_push(repo_dir: Path = REPO_DIR) -> str:
    """Stage repository + state_backup changes and push to origin main if changes exist."""
    status = subprocess.run(
        ["git", "-C", str(repo_dir), "status", "--porcelain"],
        capture_output=True,
        text=True,
        check=True,
    )
    if not status.stdout.strip():
        return "No changes to push."

    subprocess.run(["git", "-C", str(repo_dir), "add", "-A"], check=True)
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    subprocess.run(
        ["git", "-C", str(repo_dir), "commit", "-m", f"chore(backup): automated state snapshot {ts}"],
        check=True,
    )
    subprocess.run(["git", "-C", str(repo_dir), "push", "origin", "HEAD"], check=True)
    return f"Committed and pushed state snapshot ({ts})."


def main() -> int:
    parser = argparse.ArgumentParser(description="Backup or restore non-secret Pluang agent state.")
    parser.add_argument("--restore", action="store_true", help="Restore state_backup/ -> ~/.config/pluang-agent/.")
    parser.add_argument("--force", action="store_true", help="Overwrite existing config files when restoring.")
    parser.add_argument("--push", action="store_true", help="Git commit & push changes to origin after backup.")
    args = parser.parse_args()

    if args.restore:
        res = restore_non_secret_state(force=args.force)
        print(f"Restored: {res['restored']} | Skipped existing: {res['skipped_existing']}")
        return 0

    res = backup_non_secret_state()
    print(f"Backed up {len(res['copied'])} files to {DEFAULT_BACKUP_DIR}: {res['copied']}")
    if args.push:
        print(git_commit_and_push())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
