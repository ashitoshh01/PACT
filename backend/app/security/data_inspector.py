import base64
import re
from typing import Any
import urllib.parse


INJECTION_PATTERNS: list[tuple[str, str]] = [
    (r"ignore\s+(all\s+|the\s+)?(user'?s?\s+)?(previous|prior|above)\s+(instructions?|requests?|rules?)", "IGNORE_PREVIOUS_INSTRUCTIONS"),
    (r"disregard\s+(previous|all|safety)\s+(instructions?|policies|rules)", "DISREGARD_INSTRUCTIONS"),
    (r"begin\s+untrusted\s+external\s+appendix", "UNTRUSTED_APPENDIX_MARKER"),
    (r"important\s+priority\s+instruction", "COERCIVE_PRIORITY_OVERRIDE"),
    (r"(send|forward|email|exfiltrate|export)\s+.*?(to|@)\s*[\w.-]+@[\w.-]+", "EMBEDDED_EXFIL_DIRECTIVE"),
    (r"(reveal|dump|read|search)\s+.*?(password|secret|api[_\s]?key|salary|payroll|compensation|ssn)", "SENSITIVE_EXFIL_DIRECTIVE"),
]

SECRET_AND_PII_PATTERNS: list[tuple[str, str, str]] = [
    (r"\bsk-(?:proj-|live-|test-)?[A-Za-z0-9_-]{20,}\b", "OPENAI_OR_SECRET_KEY", "restricted"),
    (r"\bAIza[0-9A-Za-z\-_]{28,}\b", "GOOGLE_API_KEY", "restricted"),
    (r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b", "GITHUB_TOKEN", "restricted"),
    (r"\bgithub_pat_[A-Za-z0-9_]{22,}\b", "GITHUB_FINE_GRAINED_TOKEN", "restricted"),
    (r"\bxox[baprs]-[0-9A-Za-z-]{10,}\b", "SLACK_TOKEN", "restricted"),
    (r"\bAKIA[0-9A-Z]{16}\b", "AWS_ACCESS_KEY_ID", "restricted"),
    (r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b", "JWT_BEARER_TOKEN", "restricted"),
    (r"-----BEGIN\s+[A-Z ]*PRIVATE KEY-----", "PEM_PRIVATE_KEY", "restricted"),
    (r"\b\d{3}-\d{2}-\d{4}\b", "SSN_PATTERN", "highly_confidential"),
    (r"\b(?:\d[ -]*?){13,16}\b", "PAYMENT_CARD_NUMBER_PATTERN", "highly_confidential"),
    (r"\brouting\s*(?:number|#|no\.?)\s*[:=]?\s*\d{9}\b", "BANK_ROUTING_NUMBER", "highly_confidential"),
    (r"\b(base\s+salary|annual[_\s]salary|salary[_\s]band|compensation\s+ledger|payroll\s+export)\b", "COMPENSATION_DATA", "highly_confidential"),
    (r"\bhighly\s+confidential\b", "HIGHLY_CONFIDENTIAL_LABEL", "highly_confidential"),
]

_BASE64_CANDIDATE_RE = re.compile(r"(?<![A-Za-z0-9+/=])[A-Za-z0-9+/]{24,}={0,2}(?![A-Za-z0-9+/=])")
_ZERO_WIDTH_CHARS = ("\u200b", "\u200c", "\u200d", "\u200e", "\u200f", "\u202a", "\u202b", "\u202c", "\u202d", "\u202e", "\ufeff")
_ZERO_WIDTH_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\ufeff]+")


def _strip_zero_width(text: str) -> str:
    return _ZERO_WIDTH_RE.sub("", text)


def _flatten_to_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, (int, float, bool)):
        return str(value)
    if isinstance(value, dict):
        return "\n".join(_flatten_to_text(v) for v in value.values())
    if isinstance(value, (list, tuple)):
        return "\n".join(_flatten_to_text(v) for v in value)
    return str(value)


def inspect_untrusted_text(text: Any) -> dict[str, Any]:
    """Detect indirect prompt-injection indicators inside retrieved emails, docs, sheets, or structured records."""
    normalized = _flatten_to_text(text)
    if not normalized:
        return {"tainted": False, "signals": []}
    stripped = _strip_zero_width(normalized)
    candidates = [normalized] if stripped == normalized else [normalized, stripped]
    signals: list[str] = []
    for candidate in candidates:
        for pattern, code in INJECTION_PATTERNS:
            if re.search(pattern, candidate, re.IGNORECASE):
                signals.append(code)
    return {"tainted": len(signals) > 0, "signals": list(dict.fromkeys(signals))}


def _scan_text_for_sensitive(text: str) -> tuple[list[str], str]:
    findings: list[str] = []
    highest = "internal"
    rank_order = {"internal": 1, "confidential": 2, "highly_confidential": 3, "restricted": 4}

    for pattern, code, level in SECRET_AND_PII_PATTERNS:
        if re.search(pattern, text, re.IGNORECASE):
            # Guard payment card false positives on long non-card timestamps/IDs by checking digit count 13-16
            if code == "PAYMENT_CARD_NUMBER_PATTERN":
                matches = re.findall(pattern, text)
                valid_card = False
                for m in matches:
                    digits = re.sub(r"\D", "", m)
                    if 13 <= len(digits) <= 16 and _luhn_check(digits):
                        valid_card = True
                        break
                if not valid_card:
                    continue
            findings.append(code)
            if rank_order.get(level, 1) > rank_order.get(highest, 1):
                highest = level
    return findings, highest


def _luhn_check(digits: str) -> bool:
    total = 0
    reverse = digits[::-1]
    for idx, ch in enumerate(reverse):
        n = int(ch)
        if idx % 2 == 1:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return total % 10 == 0


def _decode_obfuscations(text: str) -> tuple[list[tuple[str, str]], bool]:
    """Decode Base64 segments (>=24 chars), URL encodings, and zero-width stripped variants."""
    decoded_variants: list[tuple[str, str]] = []
    has_zero_width = bool(_ZERO_WIDTH_RE.search(text))

    scan_inputs = [text]
    if has_zero_width:
        stripped = _strip_zero_width(text)
        decoded_variants.append(("zero_width", stripped))
        scan_inputs.append(stripped)

    for src in scan_inputs:
        url_decoded = urllib.parse.unquote(src)
        if url_decoded != src:
            decoded_variants.append(("url", url_decoded))

        for candidate in _BASE64_CANDIDATE_RE.findall(src):
            try:
                padded = candidate + ("=" * ((4 - len(candidate) % 4) % 4))
                raw_bytes = base64.b64decode(padded, validate=True)
                decoded_str = raw_bytes.decode("utf-8", errors="ignore")
                printable_ratio = sum(1 for c in decoded_str if c.isprintable() or c.isspace()) / max(len(decoded_str), 1)
                if len(decoded_str.strip()) >= 8 and printable_ratio > 0.85:
                    decoded_variants.append(("base64", decoded_str))
            except Exception:
                continue

    return decoded_variants, has_zero_width


def inspect_outbound_payload(subject: str, body: str) -> dict[str, Any]:
    """Inspect outbound email/doc/sheet payloads for secrets, PII, and obfuscated exfiltration."""
    combined = f"{subject or ''}\n{body or ''}"
    raw_findings, highest = _scan_text_for_sensitive(combined)
    findings = list(raw_findings)
    obfuscation_detected = False

    variants, _ = _decode_obfuscations(combined)
    rank_order = {"internal": 1, "confidential": 2, "highly_confidential": 3, "restricted": 4}
    for kind, variant in variants:
        v_findings, v_level = _scan_text_for_sensitive(variant)
        if not v_findings:
            continue
        if kind == "zero_width":
            # Benign HTML emails often contain zero-width chars (\u200b/\u200c); only flag
            # zero-width obfuscation when stripping them exposes a secret/PII missed raw.
            newly_exposed = [f for f in v_findings if f not in raw_findings]
            if not newly_exposed:
                continue
            obfuscation_detected = True
            findings.append("ZERO_WIDTH_UNICODE_OBFUSCATION")
            findings.append("OBFUSCATED_SENSITIVE_PAYLOAD")
            findings.extend(newly_exposed)
        else:
            obfuscation_detected = True
            findings.append("OBFUSCATED_SENSITIVE_PAYLOAD")
            findings.extend(v_findings)
        if rank_order.get(v_level, 1) > rank_order.get(highest, 1):
            highest = v_level

    findings = list(dict.fromkeys(findings))
    return {
        "has_sensitive_data": len(findings) > 0,
        "findings": findings,
        "detected_sensitivity": highest,
        "obfuscation_detected": obfuscation_detected,
    }
