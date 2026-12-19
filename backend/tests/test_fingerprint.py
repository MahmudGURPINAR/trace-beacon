"""Deterministic SHA-256 fingerprinting tests across Python, V8, Firefox/Safari, and fallback."""

from __future__ import annotations

import hashlib

from app.fingerprint import compute_fingerprint


def _sha256(raw_key: str) -> str:
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()


def test_python_stack_trace_uses_last_frame_and_normalizes_windows_posix_paths() -> None:
    """Python tracebacks pick the innermost (last) frame and normalize Windows/POSIX paths."""
    win_trace = (
        "Traceback (most recent call last):\n"
        '  File "D:\\Projects\\shop\\api\\router.py", line 18, in handle_checkout\n'
        "    return charge_card(amount)\n"
        '  File "D:\\Projects\\shop\\services\\billing.py", line 42, in charge_card\n'
        "    return amount / count\n"
        "ZeroDivisionError: division by zero"
    )
    posix_trace = (
        "Traceback (most recent call last):\n"
        '  File "/srv/app/api/router.py", line 91, in handle_checkout\n'
        "    return charge_card(amount)\n"
        '  File "/srv/app/services/billing.py", line 187, in charge_card\n'
        "    return amount / count\n"
        "ZeroDivisionError: float division by zero"
    )

    fp_win, culprit_win = compute_fingerprint("ZeroDivisionError", win_trace, "division by zero")
    fp_posix, culprit_posix = compute_fingerprint(
        "ZeroDivisionError",
        posix_trace,
        "completely different message 999",
    )

    assert culprit_win == "billing.py:charge_card"
    assert culprit_posix == "billing.py:charge_card"
    assert fp_win == fp_posix == _sha256("ZeroDivisionError|billing.py|charge_card")
    assert len(fp_win) == 64


def test_v8_chrome_and_node_stack_traces_use_first_frame_and_ignore_line_or_message() -> None:
    """V8/Chrome/Node stack traces pick the first frame and strip URL query/hash and line:col."""
    chrome_trace = (
        "TypeError: Cannot read properties of undefined (reading 'price')\n"
        "    at calculateTotal (http://localhost:5174/src/utils/cart.ts?t=1700000:42:15)\n"
        "    at CheckoutPage (http://localhost:5174/src/pages/Checkout.tsx:10:5)"
    )
    node_win_trace = (
        "TypeError: Cannot read properties of null (reading 'total')\n"
        "    at async calculateTotal (C:\\repo\\frontend\\src\\utils\\cart.ts:108:3)\n"
        "    at Object.run (C:\\repo\\frontend\\src\\main.ts:9:1)"
    )

    fp_chrome, culprit_chrome = compute_fingerprint("TypeError", chrome_trace, "msg one")
    fp_node, culprit_node = compute_fingerprint("TypeError", node_win_trace, "msg two")

    assert culprit_chrome == "cart.ts:calculateTotal"
    assert culprit_node == "cart.ts:calculateTotal"
    assert fp_chrome == fp_node == _sha256("TypeError|cart.ts|calculateTotal")

    bare_node_trace = (
        "ReferenceError: foo is not defined\n"
        "    at C:\\app\\src\\worker.js:12:5\n"
        "    at Module._compile (node:internal/modules/cjs/loader:1469:14)"
    )
    fp_bare, culprit_bare = compute_fingerprint("ReferenceError", bare_node_trace, "foo")
    assert culprit_bare == "worker.js:<anonymous>"
    assert fp_bare == _sha256("ReferenceError|worker.js|<anonymous>")


def test_firefox_and_safari_stack_traces_use_first_frame() -> None:
    """Firefox and Safari traces extract the first frame and remain stable across line changes."""
    firefox_v1 = (
        "calculateTotal@http://localhost:5174/src/utils/cart.js?v=1:42:15\n"
        "render@http://localhost:5174/src/App.js:12:3"
    )
    firefox_v2 = (
        "calculateTotal@http://127.0.0.1:5174/assets/cart.js#top:99:7\n"
        "mount@http://127.0.0.1:5174/assets/App.js:44:1"
    )

    fp_1, culprit_1 = compute_fingerprint("TypeError", firefox_v1, "msg A")
    fp_2, culprit_2 = compute_fingerprint("TypeError", firefox_v2, "msg B")

    assert culprit_1 == "cart.js:calculateTotal"
    assert culprit_2 == "cart.js:calculateTotal"
    assert fp_1 == fp_2 == _sha256("TypeError|cart.js|calculateTotal")

    anon_firefox = "@http://localhost:5174/src/main.js:5:1\n"
    fp_anon, culprit_anon = compute_fingerprint("RangeError", anon_firefox, "overflow")
    assert culprit_anon == "main.js:<anonymous>"
    assert fp_anon == _sha256("RangeError|main.js|<anonymous>")

    safari_native = "forEach@[native code]\nprocess@http://localhost:5174/app.js:12:4"
    fp_safari, culprit_safari = compute_fingerprint("TypeError", safari_native, "native err")
    assert culprit_safari == "[native code]:forEach"
    assert fp_safari == _sha256("TypeError|[native code]|forEach")


def test_frameless_fallback_normalizes_numbers_and_hex_addresses() -> None:
    """When no stack frames exist, fallback normalizes numbers and hex values in message."""
    fp_a, culprit_a = compute_fingerprint(
        "RuntimeError",
        None,
        "Order 1042 failed at object 0x7f1a2b3c after 3 retries",
    )
    fp_b, culprit_b = compute_fingerprint(
        "RuntimeError",
        "no recognizable frames here; contact ops@example.com",
        "Order 98765 failed at object 0xdeadbeef after 99 retries",
    )

    assert culprit_a == "unknown"
    assert culprit_b == "unknown"
    assert fp_a == fp_b == _sha256(
        "RuntimeError|unknown|Order <n> failed at object <n> after <n> retries"
    )


def test_different_error_type_file_or_function_produces_distinct_fingerprints() -> None:
    """Changing error class, filename, or function name must separate issues into distinct hashes."""
    trace_a = '  File "billing.py", line 10, in charge\n'
    trace_b = '  File "billing.py", line 10, in refund\n'
    trace_c = '  File "orders.py", line 10, in charge\n'

    fp_base, _ = compute_fingerprint("ValueError", trace_a)
    fp_diff_type, _ = compute_fingerprint("KeyError", trace_a)
    fp_diff_func, _ = compute_fingerprint("ValueError", trace_b)
    fp_diff_file, _ = compute_fingerprint("ValueError", trace_c)

    assert len({fp_base, fp_diff_type, fp_diff_func, fp_diff_file}) == 4
