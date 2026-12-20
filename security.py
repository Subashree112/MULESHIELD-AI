"""
Security helpers for the local web app.

* The session secret comes from MULESHIELD_SECRET_KEY, or else from a random key
  saved once beside the database file. The key file is never shipped in the ZIP.
* CSRF tokens protect every request that changes data. A token lives in the
  signed session cookie and must be sent back in a header or form field.
"""
import hmac
import os
import secrets

import config

CSRF_HEADER = "X-CSRF-Token"
CSRF_FIELD = "csrf_token"
SAFE_METHODS = ("GET", "HEAD", "OPTIONS")


def resolve_secret_key(db_path=None):
    """Return the session secret, creating a local key file on first use."""
    if config.SECRET_KEY:
        return config.SECRET_KEY
    folder = os.path.dirname(os.path.abspath(db_path or config.DATABASE_PATH))
    path = os.path.join(folder, "secret_key.txt")
    try:
        with open(path, encoding="utf-8") as handle:
            key = handle.read().strip()
        if len(key) >= 32:
            return key
    except OSError:
        pass
    key = secrets.token_hex(32)
    os.makedirs(folder, exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(key)
    return key


def current_token(session):
    """Return the CSRF token for this session, creating it when needed."""
    token = session.get("csrf_token")
    if not token:
        token = secrets.token_urlsafe(32)
        session["csrf_token"] = token
    return token


def token_is_valid(session, supplied):
    expected = session.get("csrf_token")
    return bool(expected and supplied and hmac.compare_digest(expected, supplied))
