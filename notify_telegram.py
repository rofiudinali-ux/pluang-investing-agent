#!/usr/bin/env python3
"""Send a notification message to Telegram using credentials in ~/.config/pluang-agent/telegram.env."""

import argparse
import sys
from pathlib import Path

from tg_common import ENV_PATH, load_env, send_telegram_text


def main() -> int:
    parser = argparse.ArgumentParser(description="Send a Telegram alert.")
    parser.add_argument("message", nargs="?", help="Message text (or read from stdin if omitted).")
    parser.add_argument("--file", type=Path, help="Read message text from a file.")
    args = parser.parse_args()

    if args.file:
        text = args.file.read_text(encoding="utf-8").strip()
    elif args.message:
        text = args.message.strip()
    else:
        text = sys.stdin.read().strip()

    if not text:
        print("Error: empty message.", file=sys.stderr)
        return 1

    token, chat_id = load_env(ENV_PATH)
    send_telegram_text(token, chat_id, text, timeout=20)
    print("Telegram notification sent.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
