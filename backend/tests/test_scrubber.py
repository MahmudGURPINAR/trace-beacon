"""Comprehensive PII scrubber unit tests and direct SQLite persistence verification."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

import pytest
from app.scrubber import MASK, MAX_DEPTH, is_sensitive_key, scrub_text, scrub_value
from fastapi.testclient import TestClient


@pytest.mark.parametrize(
    "key",
    [
        "password",
        "PASSWORD",
        "user_password",
        "passwd",
        "db-passwd",
        "pwd",
        "user_pwd",
        "db-pwd",
        "token",
        "auth_token",
        "access_token",
        "access-token",
        "refresh_token",
        "secret",
        "client_secret",
        "authorization",
        "Authorization",
        "api_key",
        "api-key",
        "apikey",
        "apiKey",
        "x_api_key",
        "X-API-Key",
        "credit_card",
        "credit-card",
        "card_number",
        "card-number",
        "cvv",
        "card_cvv",
        "cookie",
        "Cookie",
        "set_cookie",
        "Set-Cookie",
        "session",
        "user_session",
        "session_id",
        "X-Session-Id",
        "jwt",
        "JWT",
        "x-jwt-token",
        "private_key",
        "private-key",
        "RSA_PRIVATE_KEY",
    ],
)
def test_all_mandatory_sensitive_keys_are_masked(key: str) -> None:
    """Every mandatory sensitive key and case/hyphen variant is masked regardless of value type."""
    assert is_sensitive_key(key) is True

    for raw_value in ("super_secret_value", 987654, True, ["a", "b"], {"nested": "data"}):
        result = scrub_value({key: raw_value, "safe_field": "visible"})
        assert result[key] == MASK
        assert result["safe_field"] == "visible"


def test_non_sensitive_keys_including_pwd_substring_are_not_false_positives() -> None:
    """Non-sensitive keys remain unmasked, and 'pwd' only matches on segment boundaries."""
    payload = {
        "username": "ayse",
        "order_id": "ORD-42",
        "upwd": "not-a-pwd-segment",
        "count": 7,
        "active": True,
        "empty": None,
    }
    assert is_sensitive_key("upwd") is False
    assert scrub_value(payload) == payload


def test_nested_dicts_lists_and_tuples_are_scrubbed() -> None:
    """Nested dicts, lists, and tuples have both sensitive keys and inline text patterns scrubbed."""
    raw = {
        "request": {
            "headers": {
                "Authorization": "Bearer eyJhbGciOiJIUzI1NiJ9.secret.sig",
                "X-Custom": "contact owner@example.org",
            },
            "items": [
                {"password": "p1", "note": "card 4532-1234-5678-9014"},
                ("plain", "token=tok_inline_999&ok=1"),
                {"nested": [{"cvv": 321, "safe": 100}]},
            ],
        },
        "keep": "hello",
    }

    scrubbed = scrub_value(raw)
    assert scrubbed["request"]["headers"]["Authorization"] == MASK
    assert scrubbed["request"]["headers"]["X-Custom"] == f"contact {MASK}"
    assert scrubbed["request"]["items"][0]["password"] == MASK
    assert scrubbed["request"]["items"][0]["note"] == f"card {MASK}"
    assert scrubbed["request"]["items"][1] == ["plain", f"token={MASK}&ok=1"]
    assert scrubbed["request"]["items"][2]["nested"][0] == {"cvv": MASK, "safe": 100}
    assert scrubbed["keep"] == "hello"


def test_depth_limit_prevents_recursion_and_masks_beyond_max_depth() -> None:
    """Structures deeper than MAX_DEPTH terminate safely and mask everything at the boundary."""
    nested_dict: dict[str, Any] = {
        "password": "ultra_deep_password",
        "email": "deep@example.com",
    }
    for level in range(MAX_DEPTH + 5):
        nested_dict = {f"lvl_{level}": nested_dict}

    scrubbed_dict = scrub_value(nested_dict)
    serialized_dict = json.dumps(scrubbed_dict)
    assert "ultra_deep_password" not in serialized_dict
    assert "deep@example.com" not in serialized_dict
    assert MASK in serialized_dict

    nested_list: Any = ["secret@example.com"]
    for _ in range(MAX_DEPTH + 5):
        nested_list = [nested_list]

    scrubbed_list = scrub_value(nested_list)
    serialized_list = json.dumps(scrubbed_list)
    assert "secret@example.com" not in serialized_list
    assert MASK in serialized_list


def test_text_regex_masking_email_cards_bearer_and_inline_kv() -> None:
    """Email, Luhn-valid cards (13-16 digits/Amex), Bearer tokens, and inline kv pairs are masked."""
    assert scrub_text("Contact jane.doe+billing@corp.example.com now") == f"Contact {MASK} now"
    assert scrub_text("Card: 4532-1234-5678-9014 charged") == f"Card: {MASK} charged"
    assert scrub_text("Card: 4532 1234 5678 9014 charged") == f"Card: {MASK} charged"
    assert scrub_text("Card: 4532123456789014 charged") == f"Card: {MASK} charged"
    assert scrub_text("Card: 4111-1111-1111-1111 charged") == f"Card: {MASK} charged"
    assert scrub_text("Mastercard: 5105-1051-0510-5100 charged") == f"Mastercard: {MASK} charged"
    assert scrub_text("Card13: 4222222222222 charged") == f"Card13: {MASK} charged"
    assert scrub_text("Card14: 30569309025904 charged") == f"Card14: {MASK} charged"
    assert scrub_text("Amex: 3782-822463-10005 charged") == f"Amex: {MASK} charged"
    assert scrub_text("Amex: 3782 822463 10005 charged") == f"Amex: {MASK} charged"
    assert scrub_text("AmexPlain: 378282246310005 charged") == f"AmexPlain: {MASK} charged"
    assert (
        scrub_text("Header Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.abc-123_+/= end")
        == f"Header Authorization: Bearer {MASK} end"
    )
    assert (
        scrub_text("query password=mySecret123&api_key=tb_live_999&user=ali")
        == f"query password={MASK}&api_key={MASK}&user=ali"
    )
    assert (
        scrub_text("cfg passwd: p2, pwd=p3, access_token=at1, refresh_token=rt1, secret='s1', cvv:999")
        == f"cfg passwd:{MASK}, pwd={MASK}, access_token={MASK}, refresh_token={MASK}, secret={MASK}, cvv:{MASK}"
    )


def test_luhn_invalid_numbers_and_unix_ms_timestamps_are_not_masked() -> None:
    """13-digit Unix ms timestamps and non-Luhn order/reference numbers remain untouched."""
    samples = [
        "event_ts=1735412345678",
        "order_ref 4532-1234-5678-9010 failed",
        "tracking 1234-5678-9012-3456 pending",
        "ref13 4111111111111 ok",
        "amex_bad 3782-822463-10001 ok",
        "batch 9000123456789012 finished",
        "unicode_digits \u0661\u0661\u0661\u0661\u0661\u0661\u0661\u0661\u0661\u0661\u0661\u0661\u0661\u0661\u0661\u0663 ok",
    ]
    for sample in samples:
        assert scrub_text(sample) == sample


def test_iso_dates_and_uuids_are_not_false_positives() -> None:
    """ISO-8601 timestamps, UUIDs, IPs, and short reference numbers must not be masked."""
    samples = [
        "2026-12-19T09:16:37.123456Z",
        "2026-12-19 14:30:00+03:00",
        "2026-12-19",
        "550e8400-e29b-41d4-a716-446655440000",
        "550e8400-e29b-41d4-8716-446655440000",
        "12345678-1234-4678-a716-446655440000",
        "12345678-1234-5678-9012-123456789012",
        "Server 127.0.0.1:8010 handled request ORD-2026-0042 in 125ms",
    ]
    for sample in samples:
        assert scrub_text(sample) == sample


def test_raw_sensitive_data_is_never_written_to_sqlite(
    client: TestClient,
    db_path: Path,
    demo_project: dict[str, Any],
) -> None:
    """Direct SQLite inspection proves raw secrets never reach events or issues tables."""
    sentinels = [
        "RawPass_9981",
        "RawPasswd_9982",
        "RawPwd_9983",
        "RawTok_9984",
        "RawAccess_9985",
        "RawRefresh_9986",
        "RawSecret_9987",
        "RawBearerJwt_9988",
        "tb_live_leaked_key_9989",
        "RawApiKey2_9990",
        "4532-1234-5678-9014",
        "3782-822463-10005",
        "947",
        "victim.user@private-bank.example",
        "InlinePass_9991",
        "StackBearer_9992",
        "RawCookie_9993",
        "RawSetCookie_9994",
        "RawSession_9995",
        "RawJwt_9996",
        "RawPrivateKey_9997",
    ]

    payload = {
        "error_type": "PaymentError",
        "message": (
            "Charge failed for victim.user@private-bank.example with card 4532-1234-5678-9014 "
            "and password=InlinePass_9991 on 2026-12-19T09:16:37Z req 550e8400-e29b-41d4-a716-446655440000"
        ),
        "stack_trace": (
            "Traceback (most recent call last):\n"
            '  File "checkout.py", line 77, in pay\n'
            "    # Authorization: Bearer StackBearer_9992 amex 3782-822463-10005\n"
            "PaymentError: declined"
        ),
        "request_context": {
            "method": "POST",
            "url": "/checkout",
            "headers": {
                "Authorization": "Bearer RawBearerJwt_9988",
                "X-API-Key": "tb_live_leaked_key_9989",
                "Cookie": "sid=RawCookie_9993",
                "Set-Cookie": "sid=RawSetCookie_9994; HttpOnly",
                "X-Session-Id": "RawSession_9995",
                "X-Request-Id": "550e8400-e29b-41d4-a716-446655440000",
            },
        },
        "extra": {
            "password": "RawPass_9981",
            "passwd": "RawPasswd_9982",
            "pwd": "RawPwd_9983",
            "token": "RawTok_9984",
            "access_token": "RawAccess_9985",
            "refresh_token": "RawRefresh_9986",
            "secret": "RawSecret_9987",
            "api_key": "tb_live_leaked_key_9989",
            "apikey": "RawApiKey2_9990",
            "credit_card": "4532-1234-5678-9014",
            "card_number": "3782-822463-10005",
            "cvv": "947",
            "jwt": "RawJwt_9996",
            "private-key": "RawPrivateKey_9997",
            "safe_timestamp": "2026-12-19T09:16:37Z",
            "safe_uuid": "550e8400-e29b-41d4-a716-446655440000",
        },
    }

    response = client.post(
        "/api/v1/ingest",
        json=payload,
        headers={"X-API-Key": demo_project["api_key"]},
    )
    assert response.status_code == 201
    issue_id = response.json()["issue_id"]

    # Direct raw SQLite query on both events and issues tables
    conn = sqlite3.connect(str(db_path))
    try:
        event_rows = conn.execute("SELECT * FROM events").fetchall()
        issue_rows = conn.execute("SELECT * FROM issues").fetchall()
    finally:
        conn.close()

    assert len(event_rows) == 1
    assert len(issue_rows) == 1

    raw_db_dump = " ".join(str(col) for row in (*event_rows, *issue_rows) for col in row)
    for sentinel in sentinels:
        assert sentinel not in raw_db_dump, f"Raw sensitive sentinel leaked into SQLite: {sentinel}"

    # Verify safe ISO date and UUID survived unmasked in stored API response
    detail = client.get(f"/api/v1/issues/{issue_id}").json()
    latest = detail["latest_event"]
    assert "2026-12-19T09:16:37Z" in latest["message"]
    assert "550e8400-e29b-41d4-a716-446655440000" in latest["message"]
    assert latest["extra"]["password"] == MASK
    assert latest["extra"]["cvv"] == MASK
    assert latest["extra"]["safe_timestamp"] == "2026-12-19T09:16:37Z"
    assert latest["extra"]["safe_uuid"] == "550e8400-e29b-41d4-a716-446655440000"
    assert latest["request_context"]["headers"]["Authorization"] == MASK
    assert latest["request_context"]["headers"]["X-API-Key"] == MASK
