"""Local, deterministic scan for sensitive data before anything is indexed or sent to an LLM.

Two actions per category (configured in config/settings.yaml, sensitive_scan):
  block   the whole file is skipped and listed in the report for human review
  redact  matches are replaced with a placeholder such as [EMAIL] before chunking

Findings are reported with the match masked, so the report itself never repeats a secret.
False positives that a person has reviewed can be allowed per file in config/scan_allowlist.yaml.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

# Order matters for redaction: more specific patterns first.
PATTERNS: dict[str, re.Pattern[str]] = {
    "private_key": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    "cloud_key": re.compile(
        r"\b(?:AKIA[0-9A-Z]{16}|AIza[0-9A-Za-z_\-]{35}|gh[pousr]_[0-9A-Za-z]{36,}|xox[baprs]-[0-9A-Za-z\-]{10,}|sk-[A-Za-z0-9]{20,})\b"
    ),
    "url_credentials": re.compile(r"\b[a-z][a-z0-9+.\-]*://[^\s/:@]+:[^\s/@]+@[^\s/]+", re.IGNORECASE),
    "password": re.compile(
        r"\b(?:password|passwd|pwd|pass|kata\s*sandi|sandi)\b\s*[:=]\s*(?!\s*$)(?!\s*(?:\*+|x+|<[^>]*>|\[[^\]]*\]|n/?a|-)\s*(?:$|\s))\S+",
        re.IGNORECASE,
    ),
    "secret_assignment": re.compile(
        r"\b(?:api[_\- ]?key|secret(?:[_\- ]?key)?|access[_\- ]?token|auth[_\- ]?token|client[_\- ]?secret)\b\s*[:=]\s*['\"]?[A-Za-z0-9_\-./+=]{8,}",
        re.IGNORECASE,
    ),
    "money": re.compile(
        r"(?:\b(?:Rp|IDR|USD|SGD|EUR)\.?\s?|US\$\s?|\$\s?)\d{1,3}(?:[.,]\d{3})+(?:[.,]\d+)?(?:\s?(?:juta|miliar|ribu|million|billion|k|m|bn))?"
        r"|\b\d+(?:[.,]\d+)?\s?(?:juta|miliar)\b",
        re.IGNORECASE,
    ),
    "email": re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b"),
    "phone": re.compile(r"(?<![\w.])(?:\+62|62|0)8\d{1,3}[\s\-]?\d{3,4}[\s\-]?\d{3,5}(?![\w.])"),
    "ipv4": re.compile(r"(?<![\d.])(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)(?![\d.])"),
}

PLACEHOLDERS = {
    "email": "[EMAIL]",
    "phone": "[PHONE]",
    "ipv4": "[IP]",
    "money": "[AMOUNT]",
    "password": "[CREDENTIAL]",
    "secret_assignment": "[CREDENTIAL]",
    "url_credentials": "[CREDENTIAL]",
    "cloud_key": "[CREDENTIAL]",
    "private_key": "[CREDENTIAL]",
}

DEFAULT_POLICY = {
    "private_key": "block",
    "cloud_key": "block",
    "url_credentials": "block",
    "password": "block",
    "secret_assignment": "block",
    "money": "block",
    "email": "redact",
    "phone": "redact",
    "ipv4": "redact",
}


@dataclass
class Finding:
    category: str
    action: str
    masked: str
    context: str


@dataclass
class ScanResult:
    findings: list[Finding] = field(default_factory=list)
    text: str = ""          # text after redaction

    @property
    def blocked(self) -> bool:
        return any(f.action == "block" for f in self.findings)

    def summary(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for f in self.findings:
            out[f.category] = out.get(f.category, 0) + 1
        return out


def _mask(value: str) -> str:
    value = value.strip()
    if len(value) <= 6:
        return "*" * len(value)
    return f"{value[:3]}{'*' * min(len(value) - 5, 12)}{value[-2:]}"


def _redact_all(text: str) -> str:
    for category, pattern in PATTERNS.items():
        text = pattern.sub(PLACEHOLDERS[category], text)
    return text


def _context(text: str, start: int, end: int, width: int = 30) -> str:
    """Surrounding text for the report, with every other sensitive value replaced too."""
    left = _redact_all(text[max(0, start - width):start]).replace("\n", " ")
    right = _redact_all(text[end:end + width]).replace("\n", " ")
    return f"...{left}<{_mask(text[start:end])}>{right}..."


def scan(text: str, policy: dict[str, str] | None = None) -> ScanResult:
    policy = {**DEFAULT_POLICY, **(policy or {})}
    result = ScanResult()
    for category, pattern in PATTERNS.items():
        action = policy.get(category, "ignore")
        if action == "ignore":
            continue
        for m in pattern.finditer(text):
            result.findings.append(Finding(category, action, _mask(m.group(0)), _context(text, m.start(), m.end())))

    redacted = text
    for category, pattern in PATTERNS.items():
        if policy.get(category) in ("redact", "block"):
            redacted = pattern.sub(PLACEHOLDERS[category], redacted)
    result.text = redacted
    return result
