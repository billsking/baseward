"""Server-side browser fingerprint derived from request headers.

The fingerprint is a hint for change detection, never an authorization factor: it
is hashed so the raw header values stay out of the database, and a changed value
only triggers the second-factor challenge.
"""

from __future__ import annotations

import hashlib

from starlette.requests import Request

# Headers a browser sends consistently for the same profile; the set is deliberately
# small so routine updates (new language packs, compression tweaks) do not churn it.
FINGERPRINT_HEADERS = (
    "user-agent",
    "accept-language",
    "accept-encoding",
    "sec-ch-ua",
    "sec-ch-ua-mobile",
    "sec-ch-ua-platform",
)
USER_AGENT_MAX_LEN = 512


def browser_fingerprint(request: Request) -> str:
    """SHA-256 over the selected headers, stable for a given browser profile."""
    parts = [(request.headers.get(name) or "").strip() for name in FINGERPRINT_HEADERS]
    raw = "\n".join(parts)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def user_agent(request: Request) -> str:
    """Truncated User-Agent for the login history, kept for human inspection."""
    return (request.headers.get("user-agent") or "")[:USER_AGENT_MAX_LEN]
