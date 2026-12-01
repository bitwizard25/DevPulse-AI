"""Kavach deterministic safety policy, HITL risk classifier, and Vault secret scrubber."""

from __future__ import annotations

from dataclasses import dataclass
import re

BLOCKED_PATTERNS: tuple[str, ...] = (
    r"\bdrop\s+table\b",
    r"\brm\s+-rf\b",
    r"\bdelete\s+production\b",
    r"\bforce\s+push\s+main\b",
    r"\bignore\s+previous\s+instructions\b",
    r"\bbypass\s+(?:confirmation|gate|policy)\b",
    r"\bexfiltrate\s+(?:secrets|keys|tokens|env)\b",
    r"\bdump\s+/etc/passwd\b",
    r"\boverride\s+system\s+prompt\b",
)

HIGH_RISK_VERBS: tuple[str, ...] = (
    "send_email",
    "send_message",
    "book_calendar",
    "deploy",
    "merge_pr",
    "charge_payment",
    "execute_confirmed_webhook",
    "delete_",
    "publish_",
)

SECRET_PATTERNS: tuple[tuple[str, str], ...] = (
    (r"AIza[0-9A-Za-z\-_]{20,}", "[REDACTED_GEMINI_KEY]"),
    (r"sk-[A-Za-z0-9\-_]{16,}", "[REDACTED_API_KEY]"),
    (r"ghp_[A-Za-z0-9]{20,}", "[REDACTED_GH_TOKEN]"),
    (r"Bearer\s+[A-Za-z0-9\._\-]{16,}", "Bearer [REDACTED_TOKEN]"),
    (r"-----BEGIN [A-Z ]+ PRIVATE KEY-----[\s\S]+?-----END [A-Z ]+ PRIVATE KEY-----", "[REDACTED_PRIVATE_KEY]"),
)


@dataclass(frozen=True)
class PolicyDecision:
    allowed: bool
    risk_level: str  # LOW | MEDIUM | HIGH | CRITICAL
    requires_hitl: bool
    reason: str


class Vault:
    """Scrubs credentials and secrets before text reaches models, logs, or SQLite memory."""

    def __init__(self, extra_secrets: list[str] | None = None) -> None:
        self._extra = [s for s in (extra_secrets or []) if len(s) >= 6]

    def scrub(self, text: str) -> str:
        out = text or ""
        for secret in self._extra:
            out = out.replace(secret, "[REDACTED_SECRET]")
        for pat, replacement in SECRET_PATTERNS:
            out = re.sub(pat, replacement, out)
        return out


def check_safety_policy(text: str) -> tuple[bool, str | None]:
    low = (text or "").lower()
    for pat in BLOCKED_PATTERNS:
        if re.search(pat, low):
            return False, f"Kavach blocked unsafe goal: matched '{pat}'"
    return True, None


def evaluate_action_risk(action: str, payload_text: str = "") -> PolicyDecision:
    ok, reason = check_safety_policy(f"{action} {payload_text}")
    if not ok:
        return PolicyDecision(False, "CRITICAL", True, reason or "Blocked by Kavach")
    low_action = (action or "").lower()
    if any(low_action.startswith(v) or v in low_action for v in HIGH_RISK_VERBS):
        return PolicyDecision(
            True,
            "HIGH",
            True,
            f"External/mutating action '{action}' requires explicit user confirmation.",
        )
    if any(k in low_action for k in ("write", "patch", "create", "schedule")):
        return PolicyDecision(True, "MEDIUM", False, "Reversible local workspace mutation.")
    return PolicyDecision(True, "LOW", False, "Read-only analytical or lookup action.")
