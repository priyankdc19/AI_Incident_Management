"""Signed approval tokens: what a person approved, signed with `APPROVAL_SIGNING_KEY`.

IncidentPilot signs a token from an approved record just before execution; the remediation server
verifies it itself, so a call that did not come through an approval cannot run an action. The
token is `<payload>.<signature>`, both base64url: the payload is the canonical JSON of the bound
fields, and the signature is HMAC-SHA256 over it.
"""

import base64
import hashlib
import hmac
import json
from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Any


class InvalidTokenError(Exception):
    """The token is malformed, signed with another key, or expired."""


@dataclass(frozen=True)
class Grant:
    approval_id: str
    incident_id: str
    action: str
    params: dict[str, Any]
    proposal_version: int
    expires_at: str  # ISO 8601 with a time zone

    def allows(self, action: str, params: dict[str, Any]) -> bool:
        return (self.action, self.params) == (action, params)


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _signature(payload: bytes, key: str) -> bytes:
    if not key:
        raise ValueError("APPROVAL_SIGNING_KEY is not set")
    return hmac.new(key.encode(), payload, hashlib.sha256).digest()


def sign(grant: Grant, key: str) -> str:
    payload = json.dumps(asdict(grant), sort_keys=True, separators=(",", ":")).encode()
    return f"{_b64(payload)}.{_b64(_signature(payload, key))}"


def verify(token: str, key: str, now: datetime) -> Grant:
    """The grant inside a valid, unexpired token; raises `InvalidTokenError` otherwise."""
    try:
        encoded, signature = token.split(".")
        payload = _unb64(encoded)
        given = _unb64(signature)
    except ValueError as exc:
        raise InvalidTokenError("the approval token is malformed") from exc
    if not hmac.compare_digest(given, _signature(payload, key)):
        raise InvalidTokenError("the approval token's signature is not valid")
    try:
        grant = Grant(**json.loads(payload))
        expires = datetime.fromisoformat(grant.expires_at)
    except (TypeError, ValueError) as exc:
        raise InvalidTokenError("the approval token's content is not valid") from exc
    if now >= expires:
        raise InvalidTokenError(f"the approval token expired at {grant.expires_at}")
    return grant
