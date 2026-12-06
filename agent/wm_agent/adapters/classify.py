"""The class of an agent's error from its text, for an agent that gives no code for it.

Adapted from herder-sh/herder@45d5fe4fb16d8d026830e88a5f193c69cfe8a28c
crates/herder-adapters/src/acp/classify.rs (Apache-2.0).

The match is conservative: a `limit` pauses the session until its reset, so only wording that
names an account's usage limit, credits or quota counts, and a plain rate limit is `transient`.
What matches nothing is `fatal`. The text is only searched, never kept or logged.
"""

# Wording of an exhausted account: usage limits, credits, quota.
LIMIT = (
    "usage limit",
    "weekly limit",
    "monthly limit",
    "daily limit",
    "limit for your plan",
    "out of credits",
    "insufficient credits",
    "credit balance is too low",
    "spending limit",
    "usage balance exhausted",
    "insufficient balance",
    "exceeded your current quota",
    "insufficient_quota",
    "payment required",
)

# Wording of a missing or expired login.
AUTH = (
    "authentication required",
    "not authenticated",
    "unauthorized",
    "unauthenticated",
    "not logged in",
    "login required",
    "invalid api key",
    "invalid x-api-key",
    "token expired",
    "please log in",
)

# Wording of a failure that may pass: rate limits, overload, network.
TRANSIENT = (
    "rate limit",
    "rate_limit",
    "too many requests",
    "overloaded",
    "timed out",
    "timeout",
    "temporarily unavailable",
    "service unavailable",
    "bad gateway",
    "connection reset",
    "connection refused",
    "network error",
    "econnreset",
)


def error_class(text: str) -> str:
    """`limit`, `auth`, `transient` or `fatal`, in that order of precedence."""
    text = text.lower()
    for phrases, found in ((LIMIT, "limit"), (AUTH, "auth"), (TRANSIENT, "transient")):
        if any(phrase in text for phrase in phrases):
            return found
    return "fatal"
