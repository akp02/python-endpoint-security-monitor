"""API key checks. Only SHA-256 digests of the agents' key (key A) are kept here."""

import hashlib
import hmac
import re


def sha256(key):
    return hashlib.sha256(key).digest()


def parse_key_hash(value):
    """The digest from 64 hex characters, or None if it is unset or malformed."""
    value = (value or "").strip()
    return bytes.fromhex(value) if re.fullmatch(r"[0-9A-Fa-f]{64}", value) else None


def is_authorized(presented_key, expected_digest):
    """Constant-time comparison. Without a configured digest nothing is authorized."""
    if expected_digest is None or not presented_key:
        return False
    # Header values are decoded as latin-1, so this gives back the bytes that were sent.
    return hmac.compare_digest(sha256(presented_key.encode("latin-1", "replace")), expected_digest)
