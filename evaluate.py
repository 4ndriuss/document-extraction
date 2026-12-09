"""Evaluate extracted invoice JSON outputs against ground truth (expected.json).

Computes overall field-level accuracy, per-field accuracy, per-invoice accuracy,
null-handling accuracy, and detailed mismatch diagnostics for failure analysis.

Usage:
    python evaluate.py
    python evaluate.py --expected data/expected.json --outputs outputs
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from pathlib import Path
from typing import Any

from src.schema import EXTRACTION_FIELDS


def _normalize_whitespace(value: str) -> str:
    return re.sub(r"\s+", " ", value.strip())


def compare_field(field: str, expected: Any, actual: Any) -> tuple[bool, str | None]:
    """Compare one extracted field against its expected ground-truth value.

    Returns ``(is_correct, failure_type)``, where ``failure_type`` is ``None``
    when correct or one of: ``hallucinated_when_null``, ``missed_as_null``,
    ``type_mismatch``, ``wrong_value``.
    """
    if expected is None and actual is None:
        return True, None
    if expected is None and actual is not None:
        return False, "hallucinated_when_null"
    if expected is not None and actual is None:
        return False, "missed_as_null"

    if field == "total_amount":
        try:
            exp_num = float(expected)
            act_num = float(actual)
        except (TypeError, ValueError):
            return False, "type_mismatch"
        if math.isfinite(exp_num) and math.isfinite(act_num) and abs(exp_num - act_num) <= 0.01:
            return True, None
        return False, "wrong_value"

    if not isinstance(expected, str) or not isinstance(actual, str):
        return False, "type_mismatch"

    exp_str = _normalize_whitespace(expected)
    act_str = _normalize_whitespace(actual)

    if field == "currency":
        return (exp_str.upper() == act_str.upper(), None if exp_str.upper() == act_str.upper() else "wrong_value")

    if field == "vendor_name":
        match = exp_str.casefold() == act_str.casefold()
        return match, None if match else "wrong_value"

    # invoice_number, invoice_date, due_date: exact match after trimming whitespace
    match = exp_str == act_str
    return match, None if match else "wrong_value"


def evaluate_dataset(expected_path: Path, outputs_dir: Path) -> dict[str, Any]:
    records = json.loads(expected_path.read_text(encoding="utf-8"))

    total_fields = 0
    total_correct = 0
    null_expected_total = 0
    null_expected_correct = 0
    non_null_expected_total = 0
    non_null_expected_correct = 0

    field_stats: dict[str, dict[str, int]] = {
        f: {"correct": 0, "total": 0} for f in EXTRACTION_FIELDS
    }
    invoice_results: list[dict[str, Any]] = []
    mismatches: list[dict[str, Any]] = []

    for rec in records:
        filename = rec["file"]
        stem = Path(filename).stem
        output_file = outputs_dir / f"{stem}.json"

        if not output_file.is_file():
            raise FileNotFoundError(
                f"Missing extraction output '{output_file}' for '{filename}'. "
                "Run 'python extract.py' first."
            )

        actual_data = json.loads(output_file.read_text(encoding="utf-8"))
        expected_data = rec["expected"]

        inv_correct = 0
        inv_failed_fields: list[str] = []

        for field in EXTRACTION_FIELDS:
            exp_val = expected_data.get(field)
            act_val = actual_data.get(field)
            is_ok, failure_type = compare_field(field, exp_val, act_val)

            total_fields += 1
            field_stats[field]["total"] += 1

            if exp_val is None:
                null_expected_total += 1
            else:
                non_null_expected_total += 1

            if is_ok:
                total_correct += 1
                inv_correct += 1
                field_stats[field]["correct"] += 1
                if exp_val is None:
                    null_expected_correct += 1
                else:
                    non_null_expected_correct += 1
            else:
                inv_failed_fields.append(field)
                mismatches.append(
                    {
                        "file": filename,
                        "category": rec.get("category", ""),
                        "field": field,
                        "expected": exp_val,
                        "actual": act_val,
                        "failure_type": failure_type,
                    }
                )

        inv_total = len(EXTRACTION_FIELDS)
        invoice_results.append(
            {
                "file": filename,
                "category": rec.get("category", ""),
                "correct": inv_correct,
                "total": inv_total,
                "accuracy": round(inv_correct / inv_total * 100.0, 2),
                "failed_fields": inv_failed_fields,
            }
        )

    per_field_summary = {
        f: {
            "correct": s["correct"],
            "total": s["total"],
            "accuracy": round(s["correct"] / s["total"] * 100.0, 2) if s["total"] else 0.0,
        }
        for f, s in field_stats.items()
    }

    return {
        "overall": {
            "correct": total_correct,
            "total": total_fields,
            "accuracy": round(total_correct / total_fields * 100.0, 2) if total_fields else 0.0,
            "non_null_correct": non_null_expected_correct,
            "non_null_total": non_null_expected_total,
            "non_null_accuracy": (
                round(non_null_expected_correct / non_null_expected_total * 100.0, 2)
                if non_null_expected_total
                else 0.0
            ),
            "null_correct": null_expected_correct,
            "null_total": null_expected_total,
            "null_accuracy": (
                round(null_expected_correct / null_expected_total * 100.0, 2)
                if null_expected_total
                else 0.0
            ),
        },
        "per_field": per_field_summary,
        "per_invoice": invoice_results,
        "mismatches": mismatches,
    }


def format_markdown_report(report: dict[str, Any]) -> str:
    ov = report["overall"]
    lines: list[str] = [
        "# Evaluation Report — Field-Level Accuracy",
        "",
        "## Overall Summary",
        "",
        f"- **Overall Field-Level Accuracy**: **{ov['correct']} / {ov['total']} ({ov['accuracy']:.2f}%)**",
        f"- **Non-null Field Accuracy**: {ov['non_null_correct']} / {ov['non_null_total']} ({ov['non_null_accuracy']:.2f}%)",
        f"- **Null-Handling Accuracy** *(anti-hallucination)*: {ov['null_correct']} / {ov['null_total']} ({ov['null_accuracy']:.2f}%)",
        "",
        "## Accuracy by Invoice",
        "",
        "| Invoice File | Category | Correct / Total | Accuracy | Failed Fields |",
        "| :--- | :--- | :---: | :---: | :--- |",
    ]
    for row in report["per_invoice"]:
        failed = ", ".join(f"`{f}`" for f in row["failed_fields"]) if row["failed_fields"] else "None"
        lines.append(
            f"| `{row['file']}` | {row['category']} | {row['correct']} / {row['total']} "
            f"| {row['accuracy']:.2f}% | {failed} |"
        )

    lines.extend(
        [
            "",
            "## Accuracy by Field",
            "",
            "| Field | Correct / Total | Accuracy |",
            "| :--- | :---: | :---: |",
        ]
    )
    for field, stats in report["per_field"].items():
        lines.append(f"| `{field}` | {stats['correct']} / {stats['total']} | {stats['accuracy']:.2f}% |")

    lines.extend(["", "## Mismatches (Failure Candidates)", ""])
    if not report["mismatches"]:
        lines.append("_No mismatches found (100% accuracy on this run)._")
    else:
        lines.extend(
            [
                "| Invoice File | Field | Expected | Actual | Failure Type |",
                "| :--- | :--- | :--- | :--- | :--- |",
            ]
        )
        for m in report["mismatches"]:
            exp_repr = json.dumps(m["expected"])
            act_repr = json.dumps(m["actual"])
            lines.append(
                f"| `{m['file']}` | `{m['field']}` | `{exp_repr}` | `{act_repr}` | `{m['failure_type']}` |"
            )

    lines.append("")
    return "\n".join(lines)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Evaluate actual invoice JSON outputs against expected ground truth."
    )
    parser.add_argument(
        "--expected",
        "-e",
        type=Path,
        default=Path("data/expected.json"),
        help="Path to expected ground-truth JSON file (default: data/expected.json).",
    )
    parser.add_argument(
        "--outputs",
        "-o",
        type=Path,
        default=Path("outputs"),
        help="Directory containing extracted per-invoice JSON files (default: outputs).",
    )
    parser.add_argument(
        "--report-json",
        type=Path,
        default=Path("outputs/evaluation_report.json"),
        help="Output path for JSON evaluation report (default: outputs/evaluation_report.json).",
    )
    parser.add_argument(
        "--report-md",
        type=Path,
        default=Path("outputs/accuracy_table.md"),
        help="Output path for Markdown accuracy table (default: outputs/accuracy_table.md).",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        report = evaluate_dataset(args.expected, args.outputs)
    except FileNotFoundError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    markdown = format_markdown_report(report)
    print(markdown)

    args.report_json.parent.mkdir(parents=True, exist_ok=True)
    args.report_json.write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    args.report_md.write_text(markdown, encoding="utf-8")
    print(f"Saved JSON report to {args.report_json}")
    print(f"Saved Markdown table to {args.report_md}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
