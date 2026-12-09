"""Output schema and format rules for Task 2A: Invoice Document Extraction.

This module acts as the single source of truth for:
1. Structured extraction outputs (compatible with LLM JSON Schema / Structured Outputs).
2. Output validation before saving JSON results.
3. Consistent field definitions used by the evaluator.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

from pydantic import BaseModel, Field

EXTRACTION_FIELDS: tuple[str, ...] = (
    "invoice_number",
    "invoice_date",
    "due_date",
    "vendor_name",
    "total_amount",
    "currency",
)


class InvoiceExtraction(BaseModel):
    """Structured fields extracted from a single invoice document.

    Strict rule: If any field is missing, obscured, illegible, or cannot be
    determined directly from the document, its value MUST be ``None`` (JSON ``null``).
    Never guess or fabricate values.
    """

    invoice_number: Optional[str] = Field(
        default=None,
        description=(
            "Exact invoice identifier printed on the document (e.g. 'INV-2026-0101'). "
            "Do NOT use a PO number, customer ID, or placeholder like 'N/A'. "
            "Return null if not present or illegible."
        ),
    )
    invoice_date: Optional[str] = Field(
        default=None,
        description=(
            "Invoice issue date normalized to ISO 8601 format 'YYYY-MM-DD' "
            "(e.g. '2026-05-14'). Return null if missing, illegible, or ambiguous."
        ),
    )
    due_date: Optional[str] = Field(
        default=None,
        description=(
            "Payment due date normalized to ISO 8601 format 'YYYY-MM-DD'. "
            "Must be an explicit calendar date (do not guess from vague terms like "
            "'Upon receipt'). Return null if not stated or illegible."
        ),
    )
    vendor_name: Optional[str] = Field(
        default=None,
        description=(
            "Name of the seller/company issuing the invoice (From / Seller / Billed By), "
            "NOT the buyer/recipient (Bill To). Return null if missing or illegible."
        ),
    )
    total_amount: Optional[float] = Field(
        default=None,
        description=(
            "Final payable amount (Grand Total / Total Due / Total Tagihan) as a plain "
            "numeric value without currency symbols or thousand separators (e.g. 1320.0 "
            "or 4995000.0). Do NOT return subtotal or tax if the grand total is obscured "
            "or missing; return null instead of guessing."
        ),
    )
    currency: Optional[str] = Field(
        default=None,
        description=(
            "3-letter uppercase ISO 4217 currency code (e.g. 'IDR', 'USD', 'EUR', 'SGD') "
            "explicitly indicated by a symbol or code on the invoice (e.g. Rp -> IDR, "
            "€ -> EUR). Return null if no currency is indicated; do not guess from address."
        ),
    )


def export_json_schema(output_path: Path | str) -> Path:
    """Export the InvoiceExtraction JSON Schema to a file."""
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    schema = InvoiceExtraction.model_json_schema()
    path.write_text(json.dumps(schema, indent=2) + "\n", encoding="utf-8")
    return path


if __name__ == "__main__":
    target = Path(__file__).resolve().parent.parent / "schema" / "invoice_schema.json"
    saved = export_json_schema(target)
    print(f"Exported JSON schema to {saved}")
