from __future__ import annotations

import re

_TOKEN_CHUNK_RE = re.compile(r"[A-Za-z0-9_]+|[\u4e00-\u9fff]|[^\sA-Za-z0-9_]")


def calculate_tokens(text: str) -> int:
    """Estimate token count consistently without external tokenizer downloads."""
    if not text:
        return 0
    # Approximate BPE token density (~1.3 tokens per word / sub-token)
    pieces = _TOKEN_CHUNK_RE.findall(text)
    if not pieces:
        return max(1, len(text) // 4)
    return max(1, int(round(len(pieces) * 1.15)))


def calculate_segment_token_counts(text: str, answer: str | None = None) -> tuple[int, int]:
    """Return (word_count, token_count) matching Dify segment metrics."""
    combined = f"{text or ''}\n{answer or ''}".strip() if answer else (text or "")
    words = len(re.findall(r"\S+", combined))
    tokens = calculate_tokens(combined)
    return words, tokens
