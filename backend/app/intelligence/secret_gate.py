"""Pre-ingest secret / credential exclusion gate.

Real secrets must never be persisted, embedded, logged, summarized, or sent to
third-party embedding/LLM providers. Example/template env files may be indexed
only after value redaction.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

# Paths that must never enter the index as-is.
SECRET_BASENAME_DENYLIST = frozenset(
    {
        ".env",
        ".env.local",
        ".env.development",
        ".env.production",
        ".env.staging",
        ".env.test",
        ".env.development.local",
        ".env.production.local",
        "credentials.json",
        "service-account.json",
        "id_rsa",
        "id_dsa",
        "id_ecdsa",
        "id_ed25519",
        ".npmrc",
        ".pypirc",
        "secrets.yaml",
        "secrets.yml",
        "secrets.toml",
        "secrets.json",
    }
)

SECRET_PATH_GLOBS = (
    re.compile(r"(^|/|\\)\.env($|\.|/)"),
    re.compile(r"(^|/|\\)secrets?(/|\\)", re.IGNORECASE),
    re.compile(r"(^|/|\\)\.aws(/|\\)"),
    re.compile(r"(^|/|\\)\.ssh(/|\\)"),
    re.compile(r"(^|/|\\)id_(rsa|dsa|ecdsa|ed25519)(\.pub)?$", re.IGNORECASE),
    re.compile(r"\.(pem|p12|pfx|key|keystore|jks)$", re.IGNORECASE),
    re.compile(r"(^|/|\\)credentials\.(json|yml|yaml|toml|ini)$", re.IGNORECASE),
    re.compile(r"(^|/|\\)service[-_]?account.*\.json$", re.IGNORECASE),
)

# Templates may be indexed after redaction.
REDACTABLE_EXAMPLE_BASENAMES = frozenset(
    {
        ".env.example",
        ".env.sample",
        ".env.template",
        ".env.dist",
    }
)

_SECRET_LINE_RE = re.compile(
    r"(?i)^\s*(?:export\s+)?"
    r"([A-Z0-9_]*(?:SECRET|TOKEN|PASSWORD|PASSWD|API[_-]?KEY|PRIVATE[_-]?KEY|"
    r"ACCESS[_-]?KEY|AUTH|CREDENTIAL|DATABASE_URL|DSN)[A-Z0-9_]*)\s*=\s*.+$"
)
_HIGH_ENTROPY_ASSIGN_RE = re.compile(
    r"(?i)^\s*(?:export\s+)?([A-Z0-9_]+)\s*=\s*['\"]?([A-Za-z0-9_\-+/=]{24,})['\"]?\s*$"
)
_PRIVATE_KEY_RE = re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")


@dataclass(frozen=True)
class SecretGateDecision:
    path: str
    action: str  # "allow" | "deny" | "redact"
    reason: str


def classify_path_for_secrets(path: str) -> SecretGateDecision:
    """Decide whether a relative path may be indexed."""
    normalized = path.replace("\\", "/")
    base = Path(normalized).name.lower()
    if base in REDACTABLE_EXAMPLE_BASENAMES:
        return SecretGateDecision(path=normalized, action="redact", reason="env_example")
    if base in {b.lower() for b in SECRET_BASENAME_DENYLIST}:
        return SecretGateDecision(path=normalized, action="deny", reason="secret_basename")
    for pattern in SECRET_PATH_GLOBS:
        if pattern.search(normalized):
            # Allow .env.example-style names already handled above.
            if base.endswith((".example", ".sample", ".template", ".dist")):
                return SecretGateDecision(path=normalized, action="redact", reason="env_example")
            return SecretGateDecision(path=normalized, action="deny", reason="secret_path_pattern")
    return SecretGateDecision(path=normalized, action="allow", reason="ok")


def content_looks_like_secret(text: str) -> bool:
    if not text:
        return False
    if _PRIVATE_KEY_RE.search(text):
        return True
    hits = 0
    for line in text.splitlines()[:200]:
        if _SECRET_LINE_RE.match(line) or _HIGH_ENTROPY_ASSIGN_RE.match(line):
            hits += 1
            if hits >= 2:
                return True
    return False


def redact_env_example(text: str) -> str:
    """Replace values in KEY=value lines while preserving keys/comments."""
    out: list[str] = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            out.append(line)
            continue
        if "=" not in line:
            out.append(line)
            continue
        key, _, _value = line.partition("=")
        out.append(f"{key}=<REDACTED>")
    return "\n".join(out)


def gate_file_for_index(path: str, content: str | None = None) -> tuple[str, str | None, str]:
    """Return (action, possibly_redacted_content, reason).

    action is allow|deny|redact.
    """
    decision = classify_path_for_secrets(path)
    if decision.action == "deny":
        return "deny", None, decision.reason
    if decision.action == "redact":
        return "redact", redact_env_example(content or ""), decision.reason
    if content and content_looks_like_secret(content):
        return "deny", None, "high_entropy_secret_content"
    return "allow", content, "ok"
