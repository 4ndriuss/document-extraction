"""Multimodal invoice extractor powered by Google Gemini (google-genai SDK).

Sends PDF, PNG/JPG/WEBP, or plain-text invoices directly to Gemini with
Structured Outputs bound to ``InvoiceExtraction`` so every response is valid JSON
conforming to the schema.
"""

from __future__ import annotations

import os
import time
from pathlib import Path

from dotenv import load_dotenv
from google import genai
from google.genai import errors, types

from src.schema import InvoiceExtraction

DEFAULT_MODEL = "gemini-3.5-flash-lite"

SUPPORTED_MIME_TYPES: dict[str, str] = {
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".txt": "text/plain",
}

SYSTEM_INSTRUCTION = """\
You are a high-precision invoice document extraction system.
Your job is to extract structured fields ONLY from information explicitly visible
or stated in the provided invoice document.

Strict anti-hallucination rules:
1. Missing, obscured, illegible, or placeholder fields (such as 'N/A', '-', 'TBD',
   'not yet assigned', or values covered by ink blotches/damage) MUST be returned
   as null. NEVER guess, estimate, or infer missing values.
2. invoice_number: Extract the exact invoice / faktur identifier. Do NOT use a
   Purchase Order (PO) number, shipment reference, bank account, or customer ID.
3. invoice_date and due_date: Normalize explicit calendar dates to ISO 8601
   'YYYY-MM-DD' (handle localized month names like Indonesian 'Mei'/'Juni' and
   European DD.MM.YYYY). For due_date, only extract an explicit calendar date;
   vague payment terms like 'Upon receipt' or 'Net 30' without a printed calendar
   date MUST return null.
4. vendor_name: Extract the seller/issuer company name (From / Seller / Billed By),
   NOT the buyer/recipient (Bill To / Consignee / Ditagihkan Kepada).
5. total_amount: Extract ONLY the final payable amount (Grand Total / Total Due /
   Total Payable / Total Tagihan) as a plain numeric value without currency
   symbols or thousand separators. Correctly parse US/international numbers
   (e.g. 1,320.00 -> 1320.0) and European/Indonesian numbers
   (e.g. 1.844,50 -> 1844.5; 4.995.000 -> 4995000.0). If the grand total is
   missing or obscured, do NOT substitute Subtotal and do NOT guess unknown
   taxes/surcharges — return null.
6. currency: Return the 3-letter uppercase ISO 4217 currency code (e.g. 'USD',
   'IDR', 'EUR', 'SGD') ONLY if explicitly indicated by a currency code or symbol
   on the invoice (e.g. Rp -> IDR, € -> EUR). If no currency symbol or code
   appears anywhere on the document, return null — do not guess from address.
"""

USER_PROMPT = (
    "Extract the invoice fields from this document strictly following the schema "
    "and anti-hallucination rules. Return null for any field that is absent, "
    "unreadable, or obscured."
)


class GeminiInvoiceExtractor:
    """Extract structured invoice fields using Gemini multimodal Structured Outputs."""

    def __init__(
        self,
        api_key: str | None = None,
        model: str | None = None,
        max_retries: int = 3,
    ) -> None:
        load_dotenv()
        resolved_key = api_key or os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
        if not resolved_key:
            raise ValueError(
                "Missing API key. Set GEMINI_API_KEY in your .env file or environment "
                "(get a free key at https://aistudio.google.com/apikey)."
            )
        self.model = model or os.getenv("GEMINI_MODEL", DEFAULT_MODEL)
        self.max_retries = max_retries
        self.client = genai.Client(api_key=resolved_key)

    def _build_contents(self, file_path: Path) -> list[types.Part | str]:
        suffix = file_path.suffix.lower()
        if suffix not in SUPPORTED_MIME_TYPES:
            supported = ", ".join(sorted(SUPPORTED_MIME_TYPES))
            raise ValueError(f"Unsupported file type '{suffix}'. Supported: {supported}")

        if suffix == ".txt":
            raw_text = file_path.read_text(encoding="utf-8", errors="replace")
            return [
                USER_PROMPT,
                f"--- BEGIN INVOICE DOCUMENT ({file_path.name}) ---\n{raw_text}\n--- END INVOICE DOCUMENT ---",
            ]

        mime_type = SUPPORTED_MIME_TYPES[suffix]
        file_bytes = file_path.read_bytes()
        return [
            types.Part.from_bytes(data=file_bytes, mime_type=mime_type),
            USER_PROMPT,
        ]

    def extract_file(self, file_path: Path | str) -> InvoiceExtraction:
        """Run multimodal extraction on a single PDF, image, or text invoice."""
        path = Path(file_path)
        if not path.is_file():
            raise FileNotFoundError(f"Invoice file not found: {path}")

        contents = self._build_contents(path)
        config = types.GenerateContentConfig(
            system_instruction=SYSTEM_INSTRUCTION,
            temperature=0.0,
            response_mime_type="application/json",
            response_schema=InvoiceExtraction,
        )

        last_err: Exception | None = None
        for attempt in range(1, self.max_retries + 1):
            try:
                response = self.client.models.generate_content(
                    model=self.model,
                    contents=contents,
                    config=config,
                )
                if isinstance(response.parsed, InvoiceExtraction):
                    return response.parsed
                if response.text:
                    return InvoiceExtraction.model_validate_json(response.text)
                raise RuntimeError(f"Empty response returned for {path.name}")
            except errors.APIError as exc:
                last_err = exc
                status = getattr(exc, "code", None)
                if status in (429, 500, 503, 504) and attempt < self.max_retries:
                    wait_s = 2**attempt * 2
                    print(
                        f"  [retry {attempt}/{self.max_retries - 1}] API status {status} "
                        f"for {path.name}; waiting {wait_s}s..."
                    )
                    time.sleep(wait_s)
                    continue
                raise

        assert last_err is not None
        raise last_err
