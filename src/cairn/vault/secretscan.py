"""Secret scan for project folders (PLAN A11, SPEC-V2 S.5.13).

Before Cairn commits a file to git it checks the bytes for things that must never leave the
server: private keys and tokens (GitHub, GitLab, Hugging Face, OpenAI/Anthropic, AWS, Slack,
Google, Cairn's own). A file with a hit is not committed; Vault health lists it, and a push is
refused until the secret is gone. The patterns are the ones the event log scrub
(cairn.secrets) and the agent safety checks (cairn.agent_safety) use, so all three agree.

    from cairn.vault.secretscan import has_secret, secret_name, safe_env
"""

from __future__ import annotations

import re
from typing import Any

SCAN_LIMIT = 5 * 1024 * 1024  # bytes of one file that are scanned

# a name that hints at a secret (an environment variable, a front matter key)
SECRET_NAME = re.compile(r"token|secret|passw|pwd|key|credential|auth|cookie|session", re.I)


def patterns() -> list[re.Pattern[str]]:
    from cairn.secrets import SECRET_PATTERNS

    out = list(SECRET_PATTERNS)
    try:
        from cairn.agent_safety import SECRET_PATTERNS as AGENT_PATTERNS

        out += [p for p in AGENT_PATTERNS if p.pattern not in {q.pattern for q in out}]
    except ImportError:  # pragma: no cover - module A10 not installed
        pass
    return out


def has_secret_text(text: str) -> bool:
    return any(p.search(text) for p in patterns())


def scrub(value: Any) -> Any:
    """`value` (text, or lists and maps of text) with every hit of the scan replaced, so the
    result never makes `has_secret` true."""
    from cairn.secrets import SECRET_MARK

    if isinstance(value, str):
        out = value
        for pat in patterns():
            out = pat.sub(SECRET_MARK, out)
        return out
    if isinstance(value, dict):
        return {k: scrub(v) for k, v in value.items()}
    if isinstance(value, list):
        return [scrub(v) for v in value]
    return value


def has_secret(data: bytes) -> bool:
    """True when the bytes look like they hold a secret (only the first SCAN_LIMIT bytes)."""
    if len(data) > SCAN_LIMIT:
        data = data[:SCAN_LIMIT]
    return has_secret_text(data.decode("utf-8", errors="ignore"))


def secret_name(name: str) -> bool:
    return bool(SECRET_NAME.search(name or ""))


def safe_env(env: Any) -> Any:
    """The part of a step's `env` map that may be written to a file: keys whose name does not
    hint at a secret and whose value does not look like one (the rest stays in the database)."""
    if not isinstance(env, dict):
        return env
    out = {}
    for k, v in env.items():
        if secret_name(str(k)):
            continue
        if isinstance(v, str) and has_secret_text(v):
            continue
        out[k] = v
    return out
