"""Deterministic SHA-256 fingerprinting and stack trace parser."""

from __future__ import annotations

import hashlib
import re

PYTHON_FRAME_RE = re.compile(r'File "([^"]+)", line \d+, in ([^\r\n]+)')
V8_FRAME_RE = re.compile(
    r"^\s*at\s+(?:async\s+)?(?:([^\s(]+)\s+\(([^)]+)\)|([^()\s]+))",
    re.MULTILINE,
)
FIREFOX_FRAME_RE = re.compile(r"^\s*([^@\s]*)@(.+)$", re.MULTILINE)
LINE_COL_SUFFIX_RE = re.compile(r"(?::\d+){1,2}$")
QUERY_HASH_RE = re.compile(r"[?#].*$")
NORMALIZE_NUMBERS_RE = re.compile(r"0x[0-9a-fA-F]+|\d+")


def _extract_basename(raw_location: str) -> str:
    """Extract normalized filename basename from a file path or URL."""
    cleaned = raw_location.strip().strip("\"'")
    cleaned = LINE_COL_SUFFIX_RE.sub("", cleaned)
    cleaned = QUERY_HASH_RE.sub("", cleaned)
    cleaned = LINE_COL_SUFFIX_RE.sub("", cleaned)
    normalized = cleaned.replace("\\", "/").rstrip("/")
    if not normalized:
        return "unknown"
    parts = [part for part in normalized.split("/") if part]
    return parts[-1] if parts else "unknown"


def _parse_frame(stack_trace: str | None) -> tuple[str, str] | None:
    """Extract (filename, function_name) for the innermost frame, or None."""
    if not stack_trace:
        return None

    py_matches = PYTHON_FRAME_RE.findall(stack_trace)
    if py_matches:
        raw_path, func_name = py_matches[-1]
        return _extract_basename(raw_path), func_name.strip() or "<module>"

    v8_match = V8_FRAME_RE.search(stack_trace)
    if v8_match:
        func_name, paren_loc, bare_loc = v8_match.groups()
        if paren_loc is not None:
            return _extract_basename(paren_loc), (func_name or "<anonymous>").strip()
        return _extract_basename(bare_loc or ""), "<anonymous>"

    for ff_match in FIREFOX_FRAME_RE.finditer(stack_trace):
        raw_func, raw_loc = ff_match.groups()
        loc = raw_loc.strip()
        if any(marker in loc for marker in (":", "/", "\\", "native code")):
            return _extract_basename(loc), raw_func.strip() or "<anonymous>"

    return None


def compute_fingerprint(
    error_type: str,
    stack_trace: str | None,
    message: str = "",
) -> tuple[str, str]:
    """Return (sha256_hex_fingerprint, culprit) deterministically."""
    clean_error_type = error_type.strip()
    frame = _parse_frame(stack_trace)

    if frame is not None:
        filename, function_name = frame
        culprit = f"{filename}:{function_name}"
        raw_key = f"{clean_error_type}|{filename}|{function_name}"
    else:
        culprit = "unknown"
        trimmed = (message or "").strip()[:120]
        normalized_msg = NORMALIZE_NUMBERS_RE.sub("<n>", trimmed)
        raw_key = f"{clean_error_type}|unknown|{normalized_msg}"

    fingerprint = hashlib.sha256(raw_key.encode("utf-8")).hexdigest()
    return fingerprint, culprit
