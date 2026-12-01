"""
PII detection and masking for inbound prompts.

Deterministic, dependency-free detectors. Each detector returns spans; the
masker replaces them with typed placeholders such as [EMAIL_REDACTED] so the
sanitized prompt can be forwarded to the LLM / cache / logs safely.
"""
import re
import time
import datetime
from dataclasses import dataclass, field
from typing import List, Dict, Optional

# Egyptian national ID governorate codes (positions 8-9)
_EG_GOV_CODES = {
    "01", "02", "03", "04", "11", "12", "13", "14", "15", "16", "17", "18", "19",
    "21", "22", "23", "24", "25", "26", "27", "28", "29", "31", "32", "33", "34",
    "35", "88",
}


def _luhn_ok(digits: str) -> bool:
    total, alt = 0, False
    for ch in reversed(digits):
        d = int(ch)
        if alt:
            d *= 2
            if d > 9:
                d -= 9
        total += d
        alt = not alt
    return total % 10 == 0


def _eg_national_id_ok(digits: str) -> bool:
    if len(digits) != 14 or digits[0] not in "23":
        return False
    year = int(digits[1:3]) + (1900 if digits[0] == "2" else 2000)
    try:
        datetime.date(year, int(digits[3:5]), int(digits[5:7]))
    except ValueError:
        return False
    return digits[7:9] in _EG_GOV_CODES


def _iban_ok(raw: str) -> bool:
    s = re.sub(r"\s", "", raw).upper()
    if not 15 <= len(s) <= 34:
        return False
    rearranged = s[4:] + s[:4]
    num = "".join(str(int(c, 36)) for c in rearranged)
    return int(num) % 97 == 1


@dataclass
class PIIMatch:
    type: str
    start: int
    end: int

    def to_dict(self) -> Dict:
        return {"type": self.type, "start": self.start, "end": self.end}


@dataclass
class PIIScanResult:
    has_pii: bool
    matches: List[PIIMatch] = field(default_factory=list)
    sanitized_prompt: str = ""
    types: List[str] = field(default_factory=list)
    counts: Dict[str, int] = field(default_factory=dict)
    latency_ms: float = 0.0


# (type, regex, validator). Order matters: more specific types claim spans first.
_DETECTORS = [
    ("API_KEY", re.compile(r"\b(?:sk-[A-Za-z0-9_-]{20,}|AKIA[0-9A-Z]{16}|ghp_[A-Za-z0-9]{30,}|AIza[0-9A-Za-z_-]{30,}|xox[baprs]-[A-Za-z0-9-]{10,})\b"), None),
    ("SECRET", re.compile(r"(?i)\b(?:password|passwd|pwd|secret|api[_-]?key|token)\s*[:=]\s*\S{4,}"), None),
    ("EMAIL", re.compile(r"(?<![\w.+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}"), None),
    ("IBAN", re.compile(r"\b[A-Z]{2}\d{2}(?:[ ]?[A-Z0-9]{4}){2,7}(?:[ ]?[A-Z0-9]{1,4})?\b"), _iban_ok),
    ("CREDIT_CARD", re.compile(r"(?<![\d-])(?:\d[ -]?){12,18}\d(?![\d-])"), lambda m: 13 <= len(re.sub(r"\D", "", m)) <= 19 and _luhn_ok(re.sub(r"\D", "", m))),
    ("NATIONAL_ID_EG", re.compile(r"(?<!\d)[23]\d{13}(?!\d)"), _eg_national_id_ok),
    ("SSN_US", re.compile(r"(?<!\d)(?!000|666|9\d\d)\d{3}-(?!00)\d{2}-(?!0000)\d{4}(?!\d)"), None),
    # Egyptian mobile: 01[0125]xxxxxxxx, optionally with +20 / 0020 prefix
    ("PHONE", re.compile(r"(?<![\w+])(?:\+?20|0020)?[ -]?0?1[0125](?:[ -]?\d){8}(?!\d)"), None),
    # International E.164-style: +CC followed by 7-12 digits with optional separators
    ("PHONE", re.compile(r"(?<![\w+])\+\d{1,3}[ -]?\(?\d{1,4}\)?(?:[ -]?\d{2,4}){2,4}(?!\d)"), None),
]


_ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")


def detect_pii(prompt: str) -> List[PIIMatch]:
    matches: List[PIIMatch] = []
    original = prompt
    prompt = prompt.translate(_ARABIC_DIGITS)  # same length, so spans map back to the original text
    for pii_type, pattern, validator in _DETECTORS:
        for m in pattern.finditer(prompt):
            if validator and not validator(m.group(0)):
                continue
            s, e = m.start(), m.end()
            if any(s < x.end and e > x.start for x in matches):
                continue  # overlaps a span already claimed by a more specific type
            matches.append(PIIMatch(pii_type, s, e))
    matches.sort(key=lambda x: x.start)
    return matches


def mask_pii(prompt: str, matches: List[PIIMatch]) -> str:
    out, last = [], 0
    for m in matches:
        out.append(prompt[last:m.start])
        out.append(f"[{m.type}_REDACTED]")
        last = m.end
    out.append(prompt[last:])
    return "".join(out)


def scan_pii(prompt: str) -> PIIScanResult:
    start = time.perf_counter()
    matches = detect_pii(prompt)
    counts: Dict[str, int] = {}
    for m in matches:
        counts[m.type] = counts.get(m.type, 0) + 1
    return PIIScanResult(
        has_pii=bool(matches),
        matches=matches,
        sanitized_prompt=mask_pii(prompt, matches) if matches else prompt,
        types=sorted(counts),
        counts=counts,
        latency_ms=round((time.perf_counter() - start) * 1000, 2),
    )
