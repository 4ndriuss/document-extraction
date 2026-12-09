# Evaluation Report — Field-Level Accuracy

## Overall Summary

- **Overall Field-Level Accuracy**: **56 / 60 (93.33%)**
- **Non-null Field Accuracy**: 50 / 53 (94.34%)
- **Null-Handling Accuracy** *(anti-hallucination)*: 6 / 7 (85.71%)

## Accuracy by Invoice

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

## Accuracy by Field

| Field | Correct / Total | Accuracy |
| :--- | :---: | :---: |
| `invoice_number` | 9 / 10 | 90.00% |
| `invoice_date` | 8 / 10 | 80.00% |
| `due_date` | 9 / 10 | 90.00% |
| `vendor_name` | 10 / 10 | 100.00% |
| `total_amount` | 10 / 10 | 100.00% |
| `currency` | 10 / 10 | 100.00% |

## Mismatches (Failure Candidates)

| Invoice File | Field | Expected | Actual | Failure Type |
| :--- | :--- | :--- | :--- | :--- |
| `inv_09_ambiguous_date_multitotal.pdf` | `invoice_date` | `null` | `"2026-04-07"` | `hallucinated_when_null` |
| `inv_10_messy_fax_lowres.png` | `invoice_number` | `"BMJ-860B/XI"` | `"BMJ-2026/XI"` | `wrong_value` |
| `inv_10_messy_fax_lowres.png` | `invoice_date` | `"2026-11-08"` | `"2026-06-04"` | `wrong_value` |
| `inv_10_messy_fax_lowres.png` | `due_date` | `"2026-11-22"` | `"2026-06-22"` | `wrong_value` |
