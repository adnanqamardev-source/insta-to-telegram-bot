"""Build Telegram media captions and follow-up messages from Instagram captions."""

from __future__ import annotations

import re
from dataclasses import dataclass

TELEGRAM_CAPTION_LIMIT = 1024
TELEGRAM_TEXT_LIMIT = 4096
FULL_CAPTION_PREFIX = "Full caption:\n\n"

_HANDLE_RE = re.compile(r"^[A-Za-z0-9_](?:[A-Za-z0-9._]{0,28}[A-Za-z0-9_])?$")


@dataclass(frozen=True)
class CaptionPlan:
    media_caption: str
    followups: tuple[str, ...] = ()


def clean_handle(*candidates: str | None) -> str | None:
    """Return the first candidate that looks like an Instagram username."""
    for candidate in candidates:
        if not candidate:
            continue
        handle = candidate.strip()
        if handle.startswith("@"):
            handle = handle[1:]
        if handle.isdigit():
            continue
        if _HANDLE_RE.fullmatch(handle):
            return handle
    return None


def credit_block(handle: str | None, source_url: str) -> str:
    lines = []
    if handle:
        lines.append(f"Credit: @{handle}")
    lines.append(f"Source: {source_url}")
    return "\n".join(lines)


def telegram_length(text: str) -> int:
    """Length in UTF-16 code units (most emoji count as two), like Telegram's entity offsets.

    This is never smaller than the Unicode code point count, so truncating and chunking against
    these units keeps captions and messages within Telegram's limits either way they are counted.
    """
    return len(text.encode("utf-16-le", "surrogatepass")) // 2


def build_caption_plan(original_caption: str | None, handle: str | None, source_url: str) -> CaptionPlan:
    """Keep the credit with the media; send the full text separately when it does not fit."""
    caption = original_caption or ""
    clean = clean_handle(handle)
    credit = credit_block(clean, source_url)
    credit_units = telegram_length(credit)
    if credit_units > TELEGRAM_CAPTION_LIMIT:
        raise ValueError("Credit block exceeds Telegram's caption limit.")

    if not caption.strip():
        return CaptionPlan(media_caption=credit)

    separator = "\n\n"
    separator_units = telegram_length(separator)
    combined = f"{caption}{separator}{credit}"
    if telegram_length(caption) + separator_units + credit_units <= TELEGRAM_CAPTION_LIMIT:
        return CaptionPlan(media_caption=combined)

    ellipsis = "…"
    available = TELEGRAM_CAPTION_LIMIT - credit_units - separator_units - telegram_length(ellipsis)
    if available > 0:
        prefix, _ = _take_prefix(caption, available)
        snippet = prefix.strip()
    else:
        snippet = ""
    if snippet:
        media_caption = f"{snippet}{ellipsis}{separator}{credit}"
    else:
        media_caption = credit

    return CaptionPlan(
        media_caption=media_caption,
        followups=_chunk_with_prefix(caption, FULL_CAPTION_PREFIX, TELEGRAM_TEXT_LIMIT),
    )


def _take_prefix(text: str, max_units: int) -> tuple[str, str]:
    units = 0
    index = 0
    for character in text:
        width = 2 if ord(character) > 0xFFFF else 1
        if units + width > max_units:
            break
        units += width
        index += 1
    return text[:index], text[index:]


def _take_chunk(text: str, limit: int) -> tuple[str, str]:
    window, rest = _take_prefix(text, limit)
    if not rest:
        return text, ""
    split_at = window.rfind("\n")
    if split_at > 0:
        cut = split_at + 1
        return text[:cut], text[cut:]
    return window, rest


def _chunk_with_prefix(text: str, prefix: str, limit: int) -> tuple[str, ...]:
    first_limit = limit - telegram_length(prefix)
    first, rest = _take_chunk(text, first_limit)
    chunks = [prefix + first]
    while rest:
        piece, rest = _take_chunk(rest, limit)
        chunks.append(piece)
    return tuple(chunks)
