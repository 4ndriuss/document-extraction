"""CLI entrypoint to extract structured JSON fields from invoice documents.

Examples:
    # Extract all invoices in invoices/ and write JSON files to outputs/
    python extract.py

    # Extract a single invoice file
    python extract.py --input invoices/inv_01_clean_corporate.pdf --output outputs

    # Use a specific Gemini model
    python extract.py --model gemini-3.5-flash-lite --delay 1.5
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from src.extractor import DEFAULT_MODEL, SUPPORTED_MIME_TYPES, GeminiInvoiceExtractor
from src.privacy import mask_pii, mask_pii_with_counts


def collect_invoice_files(input_path: Path) -> list[Path]:
    if input_path.is_file():
        return [input_path]
    if input_path.is_dir():
        files = [
            p
            for p in sorted(input_path.iterdir())
            if p.is_file() and p.suffix.lower() in SUPPORTED_MIME_TYPES
        ]
        if not files:
            raise FileNotFoundError(
                f"No supported invoice files found in {input_path}. "
                f"Supported extensions: {', '.join(sorted(SUPPORTED_MIME_TYPES))}"
            )
        return files
    raise FileNotFoundError(f"Input path does not exist: {input_path}")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Extract structured JSON fields from invoices using Gemini Vision/Multimodal LLM."
    )
    parser.add_argument(
        "--input",
        "-i",
        type=Path,
        default=Path("invoices"),
        help="Path to an invoice file or a directory of invoices (default: invoices).",
    )
    parser.add_argument(
        "--output",
        "-o",
        type=Path,
        default=Path("outputs"),
        help="Directory to write extracted JSON files (default: outputs).",
    )
    parser.add_argument(
        "--model",
        "-m",
        type=str,
        default=None,
        help=f"Gemini model name (default: GEMINI_MODEL env var or '{DEFAULT_MODEL}').",
    )
    parser.add_argument(
        "--delay",
        type=float,
        default=1.0,
        help="Seconds to pause between API calls to stay within free-tier rate limits (default: 1.0).",
    )
    parser.add_argument(
        "--log-preview",
        action="store_true",
        help="Print PII-masked text preview lines to stdout when extracting plain-text invoices.",
    )
    return parser.parse_args()


def _sync_combined_outputs(
    summary_path: Path,
    new_entries: list[dict],
    replace_all: bool,
) -> None:
    """Write or update outputs/all_outputs.json so it stays consistent with per-invoice JSONs."""
    if replace_all or not summary_path.is_file():
        merged = new_entries
    else:
        existing: list[dict] = json.loads(summary_path.read_text(encoding="utf-8"))
        by_file = {entry["file"]: entry for entry in existing}
        for entry in new_entries:
            by_file[entry["file"]] = entry
        merged = [by_file[k] for k in sorted(by_file)]

    summary_path.write_text(
        json.dumps(merged, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )


def main() -> int:
    args = parse_args()

    try:
        files = collect_invoice_files(args.input)
        extractor = GeminiInvoiceExtractor(model=args.model)
    except (FileNotFoundError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    args.output.mkdir(parents=True, exist_ok=True)
    combined_results: list[dict] = []

    print(f"Model : {extractor.model}")
    print(f"Files : {len(files)} invoice(s) -> {args.output}/\n")

    for idx, file_path in enumerate(files, start=1):
        print(f"[{idx}/{len(files)}] Extracting {file_path.name}...", end=" ", flush=True)
        t0 = time.perf_counter()
        try:
            result = extractor.extract_file(file_path)
        except Exception as exc:
            print(f"\nError extracting {file_path.name}: {mask_pii(str(exc))}", file=sys.stderr)
            return 1
        elapsed = time.perf_counter() - t0

        payload = result.model_dump()
        out_file = args.output / f"{file_path.stem}.json"
        out_file.write_text(
            json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        combined_results.append(
            {
                "file": file_path.name,
                "output_file": out_file.name,
                "model": extractor.model,
                "extracted": payload,
            }
        )
        print(f"done ({elapsed:.2f}s) -> {out_file.name}")

        if args.log_preview and file_path.suffix.lower() == ".txt":
            raw_text = file_path.read_text(encoding="utf-8", errors="replace")
            masked_text, pii_counts = mask_pii_with_counts(raw_text)
            if pii_counts:
                print(f"    [privacy] Masked PII in log preview: {pii_counts}")
                for line in masked_text.splitlines():
                    if "*" in line and not line.strip().startswith("***"):
                        print(f"    [log] {line.strip()}")

        if idx < len(files) and args.delay > 0:
            time.sleep(args.delay)

    summary_path = args.output / "all_outputs.json"
    if len(files) > 1 or summary_path.is_file():
        _sync_combined_outputs(summary_path, combined_results, replace_all=len(files) > 1)
        print(f"\nSaved combined outputs to {summary_path}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
