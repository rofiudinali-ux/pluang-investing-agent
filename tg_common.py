#!/usr/bin/env python3
"""Shared Telegram HTTP, credential loading, and Markdown-to-HTML formatting helpers (v3.1)."""

import html
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ENV_PATH = Path.home() / ".config" / "pluang-agent" / "telegram.env"
MAX_CHUNK = 3700

_CODE_BLOCK_RE = re.compile(r"```(?:[a-zA-Z0-9_+-]+)?\n?(.*?)```", re.DOTALL)
_INLINE_CODE_RE = re.compile(r"`([^`\n]+)`")
_LINK_RE = re.compile(r"\[([^\]\n]+)\]\((https?://[^\s)]+)\)")
_HEADING_RE = re.compile(r"^#{1,6}\s+(.+?)\s*$")
_HR_RE = re.compile(r"^\s*[-*_]{3,}\s*$")
_BULLET_RE = re.compile(r"^(\s*)[-*+]\s+(.+)$")
_BOLD_STAR_RE = re.compile(r"\*\*(.+?)\*\*")
_BOLD_UNDER_RE = re.compile(r"__(.+?)__")
_ITALIC_STAR_RE = re.compile(r"(?<!\*)\*([^*\n]+?)\*(?!\*)")
_BOT_TOKEN_RE = re.compile(r"bot[0-9]{6,}:[A-Za-z0-9_-]{20,}")


def redact_tokens(text: str) -> str:
    """Scrub Telegram bot tokens from error strings or logs."""
    return _BOT_TOKEN_RE.sub("bot[REDACTED]", str(text))


def load_env(path: Path = ENV_PATH) -> tuple[str, str]:
    """Load TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID from env file or process env."""
    values: dict[str, str] = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            values[k.strip()] = v.strip().strip('"').strip("'")
    token = values.get("TELEGRAM_BOT_TOKEN") or os.environ.get("TELEGRAM_BOT_TOKEN", "")
    chat_id = values.get("TELEGRAM_CHAT_ID") or os.environ.get("TELEGRAM_CHAT_ID", "")
    if not token or not chat_id:
        raise RuntimeError(f"TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID must be set (checked {path})")
    return token, chat_id


def tg_call(token: str, method: str, payload: dict | None = None, timeout: int = 40) -> dict:
    """Call a Telegram Bot API method via curl -4 with URL passed via stdin config (hides token from argv)."""
    url = f"https://api.telegram.org/bot{token}/{method}"
    cmd = ["curl", "-4", "-sS", "--max-time", str(timeout), "-K", "-"]
    if payload is not None:
        cmd.extend(["-X", "POST", "-H", "Content-Type: application/json", "-d", json.dumps(payload)])
    res = subprocess.run(cmd, input=f'url = "{url}"\n', capture_output=True, text=True, check=False)
    if res.returncode != 0:
        raise RuntimeError(f"curl {method} failed ({res.returncode}): {redact_tokens(res.stderr.strip())}")
    return json.loads(res.stdout)


def chunk_text(text: str, limit: int = MAX_CHUNK) -> list[str]:
    """Split text cleanly on line boundaries within Telegram's message size limit."""
    text = text.strip()
    if not text:
        return ["(empty response)"]
    if len(text) <= limit:
        return [text]

    chunks: list[str] = []
    buf: list[str] = []
    buf_len = 0
    for line in text.splitlines(keepends=True):
        if len(line) > limit:
            if buf:
                chunks.append("".join(buf).strip())
                buf, buf_len = [], 0
            for i in range(0, len(line), limit):
                part = line[i : i + limit].strip()
                if part:
                    chunks.append(part)
        elif buf_len + len(line) > limit:
            chunks.append("".join(buf).strip())
            buf, buf_len = [line], len(line)
        else:
            buf.append(line)
            buf_len += len(line)
    if buf:
        tail = "".join(buf).strip()
        if tail:
            chunks.append(tail)
    return chunks or ["(empty response)"]


def markdown_to_telegram_html(text: str) -> str:
    """Convert common Markdown output into safe, readable Telegram HTML."""
    placeholders: list[tuple[str, str]] = []

    def stash(html_snippet: str) -> str:
        key = f"\x00TGCODE{len(placeholders)}\x00"
        placeholders.append((key, html_snippet))
        return key

    work = _CODE_BLOCK_RE.sub(
        lambda m: stash(f"<pre>{html.escape(m.group(1).strip(), quote=False)}</pre>"),
        text,
    )
    work = _INLINE_CODE_RE.sub(
        lambda m: stash(f"<code>{html.escape(m.group(1), quote=False)}</code>"),
        work,
    )
    work = html.escape(work, quote=False)

    out_lines: list[str] = []
    for raw_line in work.splitlines():
        if _HR_RE.match(raw_line):
            continue
        heading_m = _HEADING_RE.match(raw_line)
        if heading_m:
            title = heading_m.group(1).strip()
            title = _BOLD_STAR_RE.sub(r"\1", title)
            title = _BOLD_UNDER_RE.sub(r"\1", title)
            if out_lines and out_lines[-1] != "":
                out_lines.append("")
            out_lines.append(f"<b>{title}</b>")
            continue
        bullet_m = _BULLET_RE.match(raw_line)
        if bullet_m:
            indent = "  ◦ " if len(bullet_m.group(1)) >= 2 else "• "
            out_lines.append(f"{indent}{bullet_m.group(2)}")
            continue
        out_lines.append(raw_line)

    rendered = "\n".join(out_lines)
    rendered = _LINK_RE.sub(lambda m: f'<a href="{html.escape(m.group(2), quote=True)}">{m.group(1)}</a>', rendered)
    rendered = _BOLD_STAR_RE.sub(r"<b>\1</b>", rendered)
    rendered = _BOLD_UNDER_RE.sub(r"<b>\1</b>", rendered)
    rendered = _ITALIC_STAR_RE.sub(r"<i>\1</i>", rendered)

    for key, snippet in placeholders:
        rendered = rendered.replace(key, snippet)

    return re.sub(r"\n{3,}", "\n\n", rendered).strip()


def send_telegram_text(token: str, chat_id: str, text: str, timeout: int = 20) -> None:
    """Format as Telegram HTML and send in chunks, falling back to plain text on entity errors."""
    for raw_chunk in chunk_text(text):
        formatted = markdown_to_telegram_html(raw_chunk)
        resp = tg_call(
            token,
            "sendMessage",
            {
                "chat_id": chat_id,
                "text": formatted,
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
            },
            timeout=timeout,
        )
        if not resp.get("ok"):
            print(f"HTML parse fallback triggered: {redact_tokens(str(resp))}", file=sys.stderr, flush=True)
            fallback = tg_call(
                token,
                "sendMessage",
                {
                    "chat_id": chat_id,
                    "text": raw_chunk,
                    "disable_web_page_preview": True,
                },
                timeout=timeout,
            )
            if not fallback.get("ok"):
                raise RuntimeError(f"Telegram API error: {redact_tokens(str(fallback))}")
