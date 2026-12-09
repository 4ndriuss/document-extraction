# Task 2A — Generative AI: Invoice Document Extraction

Automated invoice document extraction pipeline that converts heterogeneous invoices (`.pdf`, `.png`, `.txt`) into validated, structured JSON using a **Vision / Multimodal LLM** (`Gemini 3.5 Flash-Lite`) with Pydantic **Structured Outputs**, paired with an automated **field-level accuracy evaluator**.

---

## 1. Approach & Justification

### Chosen Approach: Vision / Multimodal LLM (`google-genai`, `gemini-3.5-flash-lite`) + Structured Outputs
Instead of building brittle format-specific regexes or chaining a separate OCR engine with a text LLM, this project sends raw PDF bytes, PNG images, and text files directly to a multimodal model (`gemini-3.5-flash-lite`) with `temperature=0.0` and a strict Pydantic `response_schema`.

**Why this approach fits the problem:**
1. **Unified pipeline across formats**: Handles digital PDFs, skewed/noisy scanned PNGs, and unstructured plain-text dumps in one codebase without maintaining separate OCR/PDF-parsing stages.
2. **Visual & layout comprehension**: Distinguishes *Seller/From* vs *Bill To*, separates prominent `PO#` distractors from `Inv No`, reads translucent stamps (`PAID`), and recognizes visually obscured regions (ink blotches covering totals) rather than hallucinating from garbled OCR tokens.
3. **Multilingual & locale-aware normalization**: Normalizes mixed-locale dates (`14 Mei 2026`, `22.06.2026`, `Nov 15, 2026` → `YYYY-MM-DD`) and number conventions (`Rp 4.995.000`, `1.844,50 €`, `$1,320.00` → plain floats) reliably.
4. **Schema-guaranteed JSON & anti-hallucination**: Binding `InvoiceExtraction` via `response_schema` guarantees valid JSON matching the exact 6 fields, while explicit system rules enforce `null` whenever a field is absent, placeholder (`N/A`), or illegible.

**Trade-offs acknowledged:**
- Requires network access and an API key (mitigated in development via Google AI Studio's free tier).
- Non-zero latency (~1–3s per invoice) compared to pure regex, and still requires strict evaluation to detect subtle hallucinations on damaged documents.

---

## 2. Output Schema & Rules

Defined in [`src/schema.py`](src/schema.py) and exported to [`schema/invoice_schema.json`](schema/invoice_schema.json):

| Field | Type | Format & Extraction Rule |
| :--- | :--- | :--- |
| `invoice_number` | `string \| null` | Exact invoice / faktur identifier. Never use PO numbers or placeholders like `N/A`. |
| `invoice_date` | `string \| null` | Issue date normalized to ISO 8601 `YYYY-MM-DD`. |
| `due_date` | `string \| null` | Explicit calendar due date (`YYYY-MM-DD`). Vague terms like `"Upon receipt"` → `null`. |
| `vendor_name` | `string \| null` | Seller / issuer name (*From*), never buyer (*Bill To*). |
| `total_amount` | `number \| null` | Final payable amount (*Grand Total / Total Due*), plain float. Never substitute Subtotal if Total is missing/obscured. |
| `currency` | `string \| null` | 3-letter ISO 4217 uppercase code (`USD`, `IDR`, `EUR`, `SGD`). Must be explicitly indicated; never guess from address. |

---

## 3. Synthetic Invoice Dataset (`invoices/`)

Generated reproducibly via `python scripts/generate_invoices.py`, with validated ground truth stored in [`data/expected.json`](data/expected.json) (**10 invoices × 6 fields = 60 fields**, including **7 `null` fields**):

| File | Format | Category | Key Test Case |
| :--- | :---: | :--- | :--- |
| `inv_01_clean_corporate.pdf` | PDF | Clean | Standard English SaaS invoice (`USD`, subtotal + 10% tax + grand total). |
| `inv_02_indonesian_idr.pdf` | PDF | Clean (ID) | Indonesian Faktur, `"14 Mei 2026"`, dot thousand separators (`Rp 4.995.000`). |
| `inv_03_european_eur.png` | PNG | Clean (EU) | European invoice (`EUR`), discount + 19% VAT, comma decimal (`1.844,50 €`). |
| `inv_04_incomplete_missing_fields.pdf` | PDF | **Incomplete** | No explicit due date (`"Upon receipt"`) & no currency anywhere → both `null`. |
| `inv_05_text_email_receipt.txt` | TXT | **Incomplete** | Plain-text `SGD` billing statement with `Invoice Number: N/A (not yet assigned)` → `null`. |
| `inv_06_messy_ocr_text.txt` | TXT | **Messy** | Simulated noisy OCR dump with typos (`lnvoice N0`, `Subtota1`) and broken columns. |
| `inv_07_messy_scanned_photo.png` | PNG | **Messy Scan** | Skewed, grainy, mildly blurred scan with translucent red `PAID` rubber stamp. |
| `inv_08_messy_smudged_hard.png` | PNG | **Messy + Hard** | Prominent `PO-55102` distractor, missing `due_date`, and opaque ink blotch obscuring both tax and `TOTAL DUE` → `total_amount` must be `null`. |
| `inv_09_ambiguous_date_multitotal.pdf` | PDF | **Ambiguous + Complex** | Cross-border `USD` invoice with ambiguous numeric date `04/07/2026` (no locale cue → `null`), `"Net 14"` terms (`due_date` → `null`), and `Invoice Total ($4,620)` vs `Balance Due ($3,000)` after deposit & credit note. |
| `inv_10_messy_fax_lowres.png` | PNG | **Degraded + Revision** | Heavily degraded phone/fax scan (perspective tilt, paper creases, coffee ring stain, flash glare, heavy noise & low-DPI JPEG compression) with manual red-ink strikethrough revising printed `Rp 1.880.000` down to `Rp 1.680.000`. |

---

## 4. Quickstart (How to Run)

### 1. Install dependencies
```bash
pip install -r requirements.txt
```

### 2. Configure API key
Copy `.env.example` to `.env` and add your Gemini API key (free key available at [Google AI Studio](https://aistudio.google.com/apikey)):
```bash
# Windows (PowerShell / CMD)
copy .env.example .env

# macOS / Linux
cp .env.example .env

# Then edit .env and set GEMINI_API_KEY=...
```

### 3. Run extraction (CLI)
```bash
# Extract all invoices in invoices/ -> outputs/
python extract.py

# Extract a single invoice
python extract.py --input invoices/inv_01_clean_corporate.pdf --output outputs

# Extract with PII-masked log previews for plain-text invoices
python extract.py --log-preview

# Run standalone PII masking demo (no API calls required)
python -m src.privacy
```

### 4. Run evaluation (Field-Level Accuracy)
```bash
python evaluate.py
```
This prints the accuracy tables to the terminal and writes:
- [`outputs/accuracy_table.md`](outputs/accuracy_table.md) — Markdown tables (overall, per-invoice, per-field, and mismatches)
- [`outputs/evaluation_report.json`](outputs/evaluation_report.json) — Machine-readable evaluation report

---

## 5. Evaluation Results & Failure Analysis

Actual results from running `python extract.py` (`gemini-3.5-flash-lite`, `temperature=0.0`) followed by `python evaluate.py` across all **10 synthetic invoices (60 fields)**:

- **Overall Field-Level Accuracy**: **56 / 60 (93.33%)**
- **Non-null Field Accuracy**: **50 / 53 (94.34%)**
- **Null-Handling Accuracy** *(anti-hallucination)*: **6 / 7 (85.71%)**

### Accuracy by Invoice

| Invoice File | Category | Correct / Total | Accuracy | Failed Fields |
| :--- | :--- | :---: | :---: | :--- |
| `inv_01_clean_corporate.pdf` | clean | 6 / 6 | 100.00% | None |
| `inv_02_indonesian_idr.pdf` | clean_localized | 6 / 6 | 100.00% | None |
| `inv_03_european_eur.png` | clean_image | 6 / 6 | 100.00% | None |
| `inv_04_incomplete_missing_fields.pdf` | incomplete | 6 / 6 | 100.00% | None |
| `inv_05_text_email_receipt.txt` | incomplete_text | 6 / 6 | 100.00% | None |
| `inv_06_messy_ocr_text.txt` | messy_text | 6 / 6 | 100.00% | None |
| `inv_07_messy_scanned_photo.png` | messy_scan | 6 / 6 | 100.00% | None |
| `inv_08_messy_smudged_hard.png` | messy_incomplete_hard | 6 / 6 | 100.00% | None |
| `inv_09_ambiguous_date_multitotal.pdf` | ambiguous_complex | 5 / 6 | 83.33% | `invoice_date` |
| `inv_10_messy_fax_lowres.png` | messy_degraded_revision | 3 / 6 | 50.00% | `invoice_number`, `invoice_date`, `due_date` |

### Accuracy by Field

| Field | Correct / Total | Accuracy |
| :--- | :---: | :---: |
| `invoice_number` | 9 / 10 | 90.00% |
| `invoice_date` | 8 / 10 | 80.00% |
| `due_date` | 9 / 10 | 90.00% |
| `vendor_name` | 10 / 10 | 100.00% |
| `total_amount` | 10 / 10 | 100.00% |
| `currency` | 10 / 10 | 100.00% |

### Mismatches Observed

| Invoice File | Field | Expected | Actual | Failure Type |
| :--- | :--- | :--- | :--- | :--- |
| `inv_09_ambiguous_date_multitotal.pdf` | `invoice_date` | `null` | `"2026-04-07"` | `hallucinated_when_null` |
| `inv_10_messy_fax_lowres.png` | `invoice_number` | `"BMJ-860B/XI"` | `"BMJ-2026/XI"` | `wrong_value` |
| `inv_10_messy_fax_lowres.png` | `invoice_date` | `"2026-11-08"` | `"2026-06-04"` | `wrong_value` |
| `inv_10_messy_fax_lowres.png` | `due_date` | `"2026-11-22"` | `"2026-06-22"` | `wrong_value` |

### Failure Analysis

#### Failure Case 1 — Locale-Bias Hallucination on Ambiguous Numeric Date (`inv_09_ambiguous_date_multitotal.pdf`)
- **What failed**: `invoice_date` returned `"2026-04-07"` instead of `null` (`hallucinated_when_null`).
- **Why it happened**: The invoice prints `Invoice Date: 04/07/2026` on a cross-border `USD` invoice with no country/locale clues and no corroborating date where day > 12, making it genuinely ambiguous between **April 7** (`MM/DD/YYYY`) and **July 4** (`DD/MM/YYYY`). Although the schema description instructs the model to return `null` when a date is ambiguous, the model defaulted to US `MM/DD/YYYY` ordering—likely biased by the English text and `USD` currency—even though international B2B invoices in `USD` frequently use `DD/MM/YYYY`. Notably, the model handled the multi-total math (`Invoice Total $4,620` minus deposit & credit → `Balance Due $3,000`) and vague `Net 14` due date (`null`) correctly.
- **How to improve**: Add an explicit date-disambiguation rule in `SYSTEM_INSTRUCTION` specifying that slash-separated dates `XX/YY/YYYY` where both `XX ≤ 12` and `YY ≤ 12` without an explicit locale or unambiguous reference date must return `null`, or pair extraction with a deterministic post-validator that flags ambiguous date formats for human review.

#### Failure Case 2 — Visual OCR Degradation & Confident Misreading Under Flash Glare (`inv_10_messy_fax_lowres.png`)
- **What failed**: `invoice_number` (`"BMJ-860B/XI"` → `"BMJ-2026/XI"`), `invoice_date` (`"2026-11-08"` → `"2026-06-04"`), and `due_date` (`"2026-11-22"` → `"2026-06-22"`).
- **Why it happened**: All three failed fields sit directly inside the upper-right **flash-glare overexposure zone**, combined with low-DPI JPEG compression (`0.54x`, quality 22), Gaussian blur, and perspective tilt. Because contrast collapsed in that region, the vision encoder misread faint glyphs (`860B` → `2026`, `08 Nov` → `04 Jun`, `22 Nov` → `22 Jun`) and **returned confident wrong values instead of abstaining with `null`**—even though the suffix `/XI` (Roman numeral 11 = November) contradicted June (`06`). Outside the glare region, the model succeeded on all three remaining fields (`vendor_name`, `currency`, and even the handwritten red-ink strikethrough revision `Rp 1.680.000` despite the coffee ring stain).
- **How to improve**:
  1. Add a lightweight image quality gate and preprocessing pipeline before LLM inference (blur/glare detection, perspective deskewing, and CLAHE local contrast enhancement) to reject or flag severely overexposed scans.
  2. Add cross-field consistency checks (e.g., validating invoice date order/suffix hints) and per-field confidence/legibility flags so low-confidence scans route to human-in-the-loop review.

---

## 6. Privacy, Data Flow & Good Practice

### 1. Synthetic Data Only
All 10 invoices in `invoices/` are 100% synthetic, generated by [`scripts/generate_invoices.py`](scripts/generate_invoices.py) using fictional company names, RFC 2606 `.example` email domains, and fake phone/NPWP/bank account numbers. No real customer or personal data is used.

### 2. Secret Protection
API keys are never committed to the repository. `.env` is listed in [`.gitignore`](.gitignore), and [`.env.example`](.env.example) provides a safe placeholder template.

### 3. Know Where Data Goes & Local Alternatives
- **What is sent to Google Gemini API (`generativelanguage.googleapis.com`)**:
  - For `.pdf` and image files (`.png`, `.jpg`, `.webp`): the **full raw file bytes** (`types.Part.from_bytes`)—meaning all text, addresses, phone numbers, emails, tax IDs, and bank account details printed on the page are transmitted.
  - For `.txt` files: the **full raw text content** and filename.
  - The extraction prompt (`SYSTEM_INSTRUCTION`, `USER_PROMPT`) and the `InvoiceExtraction` Pydantic JSON schema.
- **What stays local**: `data/expected.json`, evaluation scripts/reports, and all other workspace files are never sent to the API.
- **Local / On-Premise Alternatives** (recommended for confidential client invoices):
  - **Local Vision LLM via Ollama**: e.g., `qwen2.5vl` or `llama3.2-vision` with structured JSON output running entirely offline on internal infrastructure.
  - **Local OCR + Local LLM**: extract text locally with `pdfplumber` / `PaddleOCR` / `Tesseract`, apply local PII redaction (`src/privacy.py`), and parse fields with a local LLM via Ollama or `llama.cpp`.

### 4. Masking Personal Data in Logs & Previews
[`src/privacy.py`](src/privacy.py) implements `mask_pii()` and `mask_pii_with_counts()` to mask phone numbers, email addresses, Indonesian NPWP, IBANs, and bank account/routing numbers. [`extract.py`](extract.py) automatically applies `mask_pii()` to exception logs and to plain-text document previews (`python extract.py --log-preview`).

Verified examples from `python -m src.privacy`:
```text
[Phone (ID mobile)]
  Before: Contact: 081234568688
  After : Contact: 0812****8688

[Sanitized Log Preview: inv_06_messy_ocr_text.txt (masked: {'phone': 1, 'bank_account': 1})]
  Before: Jl. Industri Raya No 7B  -  Bekasi   Timur   telp: 021-8899-4412
  After : Jl. Industri Raya No 7B  -  Bekasi   Timur   telp: 021-****-4412
  Before: trf BCA 542-091-8821 a/n CV Sinar Teknik Abadi
  After : trf BCA ***-***-8821 a/n CV Sinar Teknik Abadi

[Email + US Phone (inv_01)]
  Before: billing@northstarcloud.example  |  +1 (415) 555-0194
  After : b******@northstarcloud.example  |  +1 (415) ***-0194
```

---

## 7. Project Structure
```text
document-extraction/
├── data/
│   └── expected.json             # Ground truth expected values (10 invoices, 60 fields)
├── invoices/                     # 10 synthetic invoices (4 PDF, 4 PNG, 2 TXT)
├── outputs/                      # Actual JSON outputs & evaluation reports
│   ├── inv_01..inv_10.json       # Per-invoice extracted JSON outputs
│   ├── all_outputs.json          # Combined extraction outputs
│   ├── accuracy_table.md         # Field-level accuracy tables & mismatches
│   └── evaluation_report.json    # Machine-readable evaluation summary
├── schema/
│   └── invoice_schema.json       # Exported JSON Schema
├── scripts/
│   └── generate_invoices.py      # Reproducible dataset & ground-truth generator
├── src/
│   ├── schema.py                 # Pydantic v2 InvoiceExtraction schema
│   ├── extractor.py              # Gemini Vision/Multimodal extractor
│   └── privacy.py                # PII masking utilities & standalone demo
├── extract.py                    # CLI extraction entrypoint
├── evaluate.py                   # CLI field-level accuracy evaluator
├── requirements.txt
├── .env.example
├── LICENSE
└── README.md
```

---

## 8. License

This project is licensed under the [MIT License](LICENSE).
