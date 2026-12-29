"""Recursive PII scrubber for payloads, headers, messages, and stack traces."""

from __future__ import annotations

import re
from typing import Any

MASK = "[MASKED]"
MAX_DEPTH = 20

SENSITIVE_KEY_SUBSTRINGS: tuple[str, ...] = (
    "password",
    "passwd",
    "token",
    "access_token",
    "refresh_token",
    "secret",
    "authorization",
    "api_key",
    "apikey",
    "x_api_key",
    "credit_card",
    "card_number",
    "cvv",
    "cookie",
    "set_cookie",
    "session",
    "session_id",
    "jwt",
    "private_key",
)

BEARER_RE = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]+")
INLINE_SECRET_RE = re.compile(
    r"(?i)\b(password|passwd|pwd|token|access_token|refresh_token|secret|api_key|apikey|cvv)"
    r"\s*([=:])\s*(?:\"[^\"]+\"|'[^']+'|[^\s,&;'\"]+)"
)
EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
AMEX_CARD_RE = re.compile(
    r"(?<![\w-])(?:\d{4}-\d{6}-\d{5}|\d{4}\s\d{6}\s\d{5})(?![\w-])",
    re.ASCII,
)
CREDIT_CARD_RE = re.compile(
    r"(?<![\w-])(?:\d{4}-\d{4}-\d{4}-\d{1,4}|\d{4}\s\d{4}\s\d{4}\s\d{1,4}|\d{13,16})(?![\w-])",
    re.ASCII,
)


def _passes_luhn(digits: str) -> bool:
    """Return True if a 13-16 ASCII digit string passes the Luhn checksum."""
    if not (13 <= len(digits) <= 16) or not all("0" <= ch <= "9" for ch in digits):
        return False
    total = 0
    for idx, ch in enumerate(reversed(digits)):
        num = ord(ch) - 48
        if idx % 2 == 1:
            num *= 2
            if num > 9:
                num -= 9
        total += num
    return total % 10 == 0


def _mask_if_luhn(match: re.Match[str]) -> str:
    """Mask matched card candidate only when its ASCII digits pass the Luhn check."""
    text = match.group(0)
    digits = "".join(ch for ch in text if "0" <= ch <= "9")
    return MASK if _passes_luhn(digits) else text


def is_sensitive_key(key: Any) -> bool:
    """Return True if a mapping key represents sensitive credentials or PII."""
    normalized = str(key).strip().lower().replace("-", "_")
    if any(token in normalized for token in SENSITIVE_KEY_SUBSTRINGS):
        return True
    segments = [seg for seg in re.split(r"[^a-z0-9]+", normalized) if seg]
    return "pwd" in segments


def scrub_text(text: str) -> str:
    """Mask Bearer tokens, inline secrets, emails, and Luhn-valid credit cards in text."""
    if not text:
        return text
    result = BEARER_RE.sub(f"Bearer {MASK}", text)
    result = INLINE_SECRET_RE.sub(rf"\1\2{MASK}", result)
    result = EMAIL_RE.sub(MASK, result)
    result = AMEX_CARD_RE.sub(_mask_if_luhn, result)
    result = CREDIT_CARD_RE.sub(_mask_if_luhn, result)
    return result


def scrub_value(value: Any, depth: int = 0) -> Any:
    """Recursively scrub dicts, lists, tuples, and strings up to MAX_DEPTH."""
    if isinstance(value, str):
        return scrub_text(value)

    if isinstance(value, dict):
        if depth >= MAX_DEPTH:
            return MASK
        scrubbed: dict[Any, Any] = {}
        for key, item in value.items():
            if is_sensitive_key(key):
                scrubbed[key] = MASK
            else:
                scrubbed[key] = scrub_value(item, depth + 1)
        return scrubbed

    if isinstance(value, list):
        if depth >= MAX_DEPTH:
            return MASK
        return [scrub_value(item, depth + 1) for item in value]

    if isinstance(value, tuple):
        if depth >= MAX_DEPTH:
            return MASK
        return [scrub_value(item, depth + 1) for item in value]

    return value
