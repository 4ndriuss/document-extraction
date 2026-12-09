"""PII & sensitive data masking utilities for safe logging and output sanitization.

Follows Section 06 (Privacy and good practice): masks personal or financial
identifiers (phone numbers, email addresses, Indonesian NPWP, IBAN, and bank
account/routing numbers) before printing document previews or error logs.

Run standalone demo (no API calls required):
    python -m src.privacy
"""

from __future__ import annotations

import re
from pathlib import Path

# Email: keep first character of local part + full domain (e.g. b******@example.com)
_EMAIL_RE = re.compile(r"\b([A-Za-z0-9._%+-])([A-Za-z0-9._%+-]*)(@[A-Za-z0-9.-]+\.[A-Za-z]{2,})\b")

# Indonesian NPWP: 02.451.889.3-045.000 -> 02.***.***.*-***.000
_NPWP_RE = re.compile(r"\b(\d{2})\.(\d{3})\.(\d{3})\.(\d)-(\d{3})\.(\d{3})\b")

# IBAN: e.g. DE89 3704 0044 0532 0130 00 -> DE89 **** **** **** **30 00
_IBAN_RE = re.compile(r"\b([A-Z]{2}\d{2}(?:[ ]?[A-Z0-9]{4}){3,7}(?:[ ]?[A-Z0-9]{1,4})?)\b")

# Indonesian mobile phones: 081234568688 / 0812-3456-8688 / +62 812-3456-8688 -> 0812****8688
_ID_MOBILE_RE = re.compile(r"(?<!\d)((?:\+62[\s-]?|0)8\d{2})([\s-]?\d{3,4}[\s-]?)(\d{4})(?!\d)")

# Indonesian landline: 021-8899-4412 -> 021-****-4412
_ID_LANDLINE_RE = re.compile(r"(?<!\d)(0\d{2,3})([-\s])(\d{3,4})([-\s])(\d{4})(?!\d)")

# US/North American phone: +1 (415) 555-0194 or (303) 555-0182 -> +1 (415) ***-0194
_US_PHONE_RE = re.compile(r"((?:\+1[\s-])?\(\d{3}\)\s?)(\d{3})(-)(\d{4})\b")

# Context-aware bank account / routing numbers (avoids masking invoice IDs, dates, or amounts)
_BANK_ACCT_RE = re.compile(
    r"(?i)(\b(?:no\.?\s*rekening|rekening|routing\s*#|account\s*(?:no\.?|#)|bca|mandiri|bni|bri)\s*:?\s*)"
    r"(\d[\d-]{5,18}\d)"
)


def _mask_digits_keep_last(token: str, keep_last: int = 4) -> str:
    """Replace digits with '*' while preserving separators and the last N digits."""
    digit_positions = [i for i, ch in enumerate(token) if ch.isdigit()]
    to_mask = set(digit_positions[:-keep_last]) if len(digit_positions) > keep_last else set(digit_positions)
    return "".join("*" if i in to_mask else ch for i, ch in enumerate(token))


def _mask_iban(match: re.Match[str]) -> str:
    raw = match.group(1)
    # Preserve first 4 chars (country + check digits) and last 4 non-space chars
    alnum_positions = [i for i, ch in enumerate(raw) if ch.isalnum()]
    if len(alnum_positions) < 12:
        return raw
    keep = set(alnum_positions[:4] + alnum_positions[-4:])
    return "".join(ch if (not ch.isalnum() or i in keep) else "*" for i, ch in enumerate(raw))


def mask_pii_with_counts(text: str) -> tuple[str, dict[str, int]]:
    """Mask PII/sensitive identifiers in text and return ``(masked_text, counts)``."""
    counts: dict[str, int] = {}

    def _sub(pattern: re.Pattern[str], repl, label: str, current: str) -> str:
        updated, n = pattern.subn(repl, current)
        if n:
            counts[label] = counts.get(label, 0) + n
        return updated

    masked = text
    masked = _sub(
        _EMAIL_RE,
        lambda m: f"{m.group(1)}{'*' * max(3, len(m.group(2)))}{m.group(3)}",
        "email",
        masked,
    )
    masked = _sub(_NPWP_RE, r"\1.***.***.*-***.\6", "npwp", masked)
    masked = _sub(_IBAN_RE, _mask_iban, "iban", masked)
    masked = _sub(
        _ID_MOBILE_RE,
        lambda m: f"{m.group(1)}{'*' * sum(ch.isdigit() for ch in m.group(2))}{m.group(3)}",
        "phone",
        masked,
    )
    masked = _sub(
        _ID_LANDLINE_RE,
        lambda m: f"{m.group(1)}{m.group(2)}{'*' * len(m.group(3))}{m.group(4)}{m.group(5)}",
        "phone",
        masked,
    )
    masked = _sub(_US_PHONE_RE, r"\1***\3\4", "phone", masked)
    masked = _sub(
        _BANK_ACCT_RE,
        lambda m: f"{m.group(1)}{_mask_digits_keep_last(m.group(2), keep_last=4)}",
        "bank_account",
        masked,
    )
    return masked, counts


def mask_pii(text: str) -> str:
    """Return a copy of ``text`` with personal and financial identifiers masked."""
    masked, _ = mask_pii_with_counts(text)
    return masked


def _run_demo() -> None:
    samples = [
        ("Phone (ID mobile)", "Contact: 081234568688"),
        ("Phone (ID landline)", "telp: 021-8899-4412"),
        ("Phone (US) + Email", "billing@northstarcloud.example  |  +1 (415) 555-0194"),
        ("NPWP + Bank Account", "NPWP: 02.451.889.3-045.000 | No. Rekening: 120-00-9845120-4"),
        ("IBAN", "IBAN: DE89 3704 0044 0532 0130 00"),
    ]
    print("=== PII Masking Examples ===")
    for label, raw in samples:
        print(f"[{label}]")
        print(f"  Before: {raw}")
        print(f"  After : {mask_pii(raw)}")

    inv_06 = Path(__file__).resolve().parent.parent / "invoices" / "inv_06_messy_ocr_text.txt"
    if inv_06.is_file():
        raw_text = inv_06.read_text(encoding="utf-8")
        masked_text, counts = mask_pii_with_counts(raw_text)
        print(f"\n=== Sanitized Log Preview: {inv_06.name} (masked: {counts}) ===")
        for line in masked_text.splitlines():
            if "*" in line and not line.strip().startswith("***"):
                print(f"  {line.strip()}")


if __name__ == "__main__":
    _run_demo()
