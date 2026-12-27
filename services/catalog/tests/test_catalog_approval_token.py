"""Approval tokens: a valid token carries its grant; tampered, foreign or late ones are refused."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from incident_catalog.approval_token import Grant, InvalidTokenError, _b64, sign, verify

KEY = "test-signing-key"
NOW = datetime(2026, 12, 27, 9, 0, tzinfo=UTC)
GRANT = Grant(
    approval_id="apr-inc-1-v1",
    incident_id="inc-1",
    action="set_db_pool_size",
    params={"pool_size": 20},
    proposal_version=1,
    expires_at=(NOW + timedelta(minutes=15)).isoformat(),
)


def test_a_valid_token_returns_its_grant() -> None:
    grant = verify(sign(GRANT, KEY), KEY, NOW)
    assert grant == GRANT
    assert grant.allows("set_db_pool_size", {"pool_size": 20})
    assert not grant.allows("set_db_pool_size", {"pool_size": 50})


def test_a_token_signed_with_another_key_is_refused() -> None:
    with pytest.raises(InvalidTokenError, match="signature"):
        verify(sign(GRANT, "another-key"), KEY, NOW)


def test_a_token_with_changed_content_is_refused() -> None:
    token = sign(GRANT, KEY)
    forged = sign(replace(GRANT, params={"pool_size": 50}), "another-key")
    tampered = forged.split(".")[0] + "." + token.split(".")[1]
    with pytest.raises(InvalidTokenError, match="signature"):
        verify(tampered, KEY, NOW)


def test_an_expired_token_is_refused() -> None:
    with pytest.raises(InvalidTokenError, match="expired"):
        verify(sign(GRANT, KEY), KEY, NOW + timedelta(minutes=15))


@pytest.mark.parametrize("token", ["", "x" * 40, "a.b.c", "not base64!.x", _b64(b"{}") + ".x"])
def test_a_malformed_token_is_refused(token: str) -> None:
    with pytest.raises(InvalidTokenError):
        verify(token, KEY, NOW)


def test_no_key_means_no_tokens() -> None:
    with pytest.raises(ValueError, match="APPROVAL_SIGNING_KEY"):
        sign(GRANT, "")
