"""Generate synthetic invoice dataset (PDF, PNG, TXT) and ground truth JSON.

Creates 10 realistic synthetic invoices in ``invoices/`` across three formats
(PDF, PNG, TXT), including clean, multi-currency, incomplete, ambiguous, and
messy/degraded cases, along with validated ground truth in ``data/expected.json``.
"""

from __future__ import annotations

from io import BytesIO
import json
import random
import sys
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.schema import InvoiceExtraction

INVOICES_DIR = ROOT / "invoices"
DATA_DIR = ROOT / "data"
FONTS_DIR = Path(r"C:\Windows\Fonts")


# ---------------------------------------------------------------------------
# Minimal pure-Python PDF 1.4 writer (selectable text + vector shapes)
# ---------------------------------------------------------------------------
class SimplePDF:
    """Lightweight single-page A4 PDF builder using built-in Type1 fonts."""

    WIDTH = 595.0
    HEIGHT = 842.0

    def __init__(self) -> None:
        self._ops: list[str] = []

    @staticmethod
    def _esc(text: str) -> str:
        safe = text.encode("latin-1", errors="replace").decode("latin-1")
        return safe.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

    def _y(self, top_y: float) -> float:
        return self.HEIGHT - top_y

    def rect(
        self,
        x: float,
        y: float,
        w: float,
        h: float,
        fill_rgb: tuple[float, float, float] | None = None,
        stroke_rgb: tuple[float, float, float] | None = None,
        line_width: float = 0.75,
    ) -> None:
        y_bottom = self._y(y + h)
        parts = ["q"]
        if fill_rgb is not None:
            parts.append(f"{fill_rgb[0]:.3f} {fill_rgb[1]:.3f} {fill_rgb[2]:.3f} rg")
        if stroke_rgb is not None:
            parts.append(f"{stroke_rgb[0]:.3f} {stroke_rgb[1]:.3f} {stroke_rgb[2]:.3f} RG")
            parts.append(f"{line_width:.2f} w")
        op = "B" if (fill_rgb and stroke_rgb) else ("f" if fill_rgb else "S")
        parts.append(f"{x:.2f} {y_bottom:.2f} {w:.2f} {h:.2f} re {op}")
        parts.append("Q")
        self._ops.append(" ".join(parts))

    def line(
        self,
        x1: float,
        y1: float,
        x2: float,
        y2: float,
        rgb: tuple[float, float, float] = (0.82, 0.84, 0.87),
        width: float = 0.75,
    ) -> None:
        self._ops.append(
            f"q {rgb[0]:.3f} {rgb[1]:.3f} {rgb[2]:.3f} RG {width:.2f} w "
            f"{x1:.2f} {self._y(y1):.2f} m {x2:.2f} {self._y(y2):.2f} l S Q"
        )

    @staticmethod
    def _approx_width(text: str, font: str, size: float) -> float:
        if font == "F3":
            return len(text) * size * 0.60
        narrow = set("ilI1.,:;|!' ")
        wide = set("MWmw@#%&")
        total = 0.0
        for ch in text:
            if ch in narrow:
                total += 0.28
            elif ch in wide:
                total += 0.78
            elif ch.isdigit() or ch in "$+-=":
                total += 0.56
            elif ch.isupper():
                total += 0.64
            else:
                total += 0.52
        return total * size * (1.05 if font == "F2" else 1.0)

    def text(
        self,
        x: float,
        y: float,
        value: str,
        font: str = "F1",
        size: float = 10.0,
        rgb: tuple[float, float, float] = (0.12, 0.14, 0.18),
        align: str = "left",
    ) -> None:
        draw_x = x
        if align == "right":
            draw_x = x - self._approx_width(value, font, size)
        elif align == "center":
            draw_x = x - self._approx_width(value, font, size) / 2.0
        baseline_y = self._y(y)
        self._ops.append(
            f"BT /{font} {size:.1f} Tf {rgb[0]:.3f} {rgb[1]:.3f} {rgb[2]:.3f} rg "
            f"1 0 0 1 {draw_x:.2f} {baseline_y:.2f} Tm ({self._esc(value)}) Tj ET"
        )

    def save(self, path: Path) -> None:
        stream_bytes = ("\n".join(self._ops) + "\n").encode("latin-1")
        objects: list[bytes] = [
            b"<< /Type /Catalog /Pages 2 0 R >>",
            b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            (
                b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
                b"/Resources << /Font << /F1 4 0 R /F2 5 0 R /F3 6 0 R >> >> "
                b"/Contents 7 0 R >>"
            ),
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Courier /Encoding /WinAnsiEncoding >>",
            f"<< /Length {len(stream_bytes)} >>\nstream\n".encode("ascii")
            + stream_bytes
            + b"endstream",
        ]

        out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
        offsets = [0]
        for idx, obj in enumerate(objects, start=1):
            offsets.append(len(out))
            out.extend(f"{idx} 0 obj\n".encode("ascii"))
            out.extend(obj)
            out.extend(b"\nendobj\n")

        xref_pos = len(out)
        out.extend(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
        out.extend(b"0000000000 65535 f \n")
        for off in offsets[1:]:
            out.extend(f"{off:010d} 00000 n \n".encode("ascii"))
        out.extend(
            f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
            f"startxref\n{xref_pos}\n%%EOF\n".encode("ascii")
        )
        path.write_bytes(bytes(out))


# ---------------------------------------------------------------------------
# Font helper for Pillow PNG rendering
# ---------------------------------------------------------------------------
def load_font(filename: str, size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    font_path = FONTS_DIR / filename
    if font_path.exists():
        return ImageFont.truetype(str(font_path), size=size)
    return ImageFont.load_default()


def draw_right(
    draw: ImageDraw.ImageDraw,
    x_right: float,
    y: float,
    text: str,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    fill: tuple[int, int, int],
) -> None:
    bbox = draw.textbbox((0, 0), text, font=font)
    w = bbox[2] - bbox[0]
    draw.text((x_right - w, y), text, font=font, fill=fill)


# ---------------------------------------------------------------------------
# Invoice generators (8 synthetic invoices)
# ---------------------------------------------------------------------------
def build_inv_01_pdf(path: Path) -> None:
    """Clean corporate SaaS invoice (EN, USD)."""
    pdf = SimplePDF()
    navy = (0.11, 0.21, 0.36)
    muted = (0.42, 0.45, 0.50)
    dark = (0.12, 0.14, 0.18)

    # Header bar
    pdf.rect(0, 0, 595, 92, fill_rgb=navy)
    pdf.text(48, 42, "Northstar Cloud Systems Inc.", font="F2", size=18, rgb=(1, 1, 1))
    pdf.text(48, 62, "440 Market Street, Suite 900, San Francisco, CA 94111", font="F1", size=9.5, rgb=(0.82, 0.88, 0.96))
    pdf.text(48, 76, "billing@northstarcloud.example  |  +1 (415) 555-0194", font="F1", size=9, rgb=(0.82, 0.88, 0.96))
    pdf.text(547, 52, "INVOICE", font="F2", size=22, rgb=(1, 1, 1), align="right")

    # Meta block
    pdf.text(48, 132, "BILL TO", font="F2", size=9, rgb=muted)
    pdf.text(48, 150, "PT Maju Bersama Digital", font="F2", size=11, rgb=dark)
    pdf.text(48, 166, "Jl. Jenderal Sudirman Kav. 52", font="F1", size=9.5, rgb=muted)
    pdf.text(48, 180, "Jakarta Selatan 12190, Indonesia", font="F1", size=9.5, rgb=muted)

    meta_rows = [
        ("Invoice Number:", "INV-2026-0101"),
        ("Invoice Date:", "2026-03-01"),
        ("Due Date:", "2026-03-31"),
        ("Currency:", "USD"),
    ]
    y = 132
    for label, val in meta_rows:
        pdf.text(355, y, label, font="F2", size=9.5, rgb=muted)
        pdf.text(547, y, val, font="F3", size=10, rgb=dark, align="right")
        y += 18

    # Line items table
    pdf.rect(48, 228, 499, 26, fill_rgb=(0.94, 0.96, 0.98))
    pdf.text(58, 245, "Description", font="F2", size=9.5, rgb=navy)
    pdf.text(350, 245, "Qty", font="F2", size=9.5, rgb=navy, align="right")
    pdf.text(445, 245, "Unit Price", font="F2", size=9.5, rgb=navy, align="right")
    pdf.text(537, 245, "Amount", font="F2", size=9.5, rgb=navy, align="right")

    items = [
        ("Enterprise Cloud Cluster - Monthly Plan (Mar 2026)", "1", "$850.00", "$850.00"),
        ("Managed PostgreSQL Database - 250 GB SSD", "1", "$250.00", "$250.00"),
        ("Dedicated Support & SLA Monitoring Add-on", "2", "$50.00", "$100.00"),
    ]
    y = 278
    for desc, qty, unit, amt in items:
        pdf.text(58, y, desc, font="F1", size=10, rgb=dark)
        pdf.text(350, y, qty, font="F3", size=10, rgb=dark, align="right")
        pdf.text(445, y, unit, font="F3", size=10, rgb=dark, align="right")
        pdf.text(537, y, amt, font="F3", size=10, rgb=dark, align="right")
        pdf.line(48, y + 10, 547, y + 10)
        y += 30

    # Summary
    y += 14
    pdf.text(370, y, "Subtotal:", font="F1", size=10, rgb=muted)
    pdf.text(537, y, "$1,200.00", font="F3", size=10, rgb=dark, align="right")
    y += 20
    pdf.text(370, y, "Sales Tax (10%):", font="F1", size=10, rgb=muted)
    pdf.text(537, y, "$120.00", font="F3", size=10, rgb=dark, align="right")
    y += 14
    pdf.rect(330, y, 217, 32, fill_rgb=navy)
    pdf.text(344, y + 20, "GRAND TOTAL", font="F2", size=10.5, rgb=(1, 1, 1))
    pdf.text(537, y + 20, "$1,320.00", font="F3", size=11.5, rgb=(1, 1, 1), align="right")

    pdf.text(48, 760, "Payment Instructions: Wire transfer to Silicon Valley Commercial Bank, Routing #121000358.", font="F1", size=8.5, rgb=muted)
    pdf.text(48, 775, "Please include Invoice Number INV-2026-0101 in the payment memo.", font="F1", size=8.5, rgb=muted)
    pdf.save(path)


def build_inv_02_pdf(path: Path) -> None:
    """Clean Indonesian invoice (Faktur, IDR with dot thousand separators)."""
    pdf = SimplePDF()
    teal = (0.06, 0.37, 0.36)
    muted = (0.40, 0.44, 0.46)
    dark = (0.12, 0.14, 0.16)

    pdf.rect(48, 42, 499, 4, fill_rgb=teal)
    pdf.text(48, 72, "PT Nusantara Logistik Sejahtera", font="F2", size=17, rgb=teal)
    pdf.text(48, 90, "Jl. Raya Cakung Cilincing Km. 4, Jakarta Utara 14130", font="F1", size=9.5, rgb=muted)
    pdf.text(48, 104, "NPWP: 02.451.889.3-045.000  |  finance@nusantaralogistik.example", font="F1", size=9, rgb=muted)
    pdf.text(547, 74, "FAKTUR TAGIHAN", font="F2", size=16, rgb=dark, align="right")

    pdf.line(48, 122, 547, 122, rgb=(0.82, 0.86, 0.86), width=1.0)

    # Buyer & metadata
    pdf.text(48, 146, "Ditagihkan Kepada:", font="F2", size=9.5, rgb=muted)
    pdf.text(48, 164, "CV Karya Mandiri", font="F2", size=11, rgb=dark)
    pdf.text(48, 180, "Jl. Ahmad Yani No. 118, Surabaya", font="F1", size=9.5, rgb=muted)

    meta = [
        ("No. Faktur:", "FKT/NLS/2026/05-088"),
        ("Tanggal Faktur:", "14 Mei 2026"),
        ("Jatuh Tempo:", "13 Juni 2026"),
        ("Mata Uang:", "IDR (Rupiah)"),
    ]
    y = 146
    for label, val in meta:
        pdf.text(320, y, label, font="F2", size=9.5, rgb=muted)
        pdf.text(547, y, val, font="F3", size=9.5, rgb=dark, align="right")
        y += 18

    # Table
    pdf.rect(48, 236, 499, 26, fill_rgb=(0.91, 0.96, 0.95))
    pdf.text(58, 253, "Uraian Layanan", font="F2", size=9.5, rgb=teal)
    pdf.text(345, 253, "Jumlah", font="F2", size=9.5, rgb=teal, align="right")
    pdf.text(440, 253, "Harga Satuan", font="F2", size=9.5, rgb=teal, align="right")
    pdf.text(537, 253, "Subtotal", font="F2", size=9.5, rgb=teal, align="right")

    rows = [
        ("Pengiriman Kargo Darat Jakarta - Surabaya", "3 truk", "Rp 1.000.000", "Rp 3.000.000"),
        ("Jasa Asuransi Muatan & Bongkar Muat", "1 paket", "Rp 1.500.000", "Rp 1.500.000"),
    ]
    y = 286
    for desc, qty, price, sub in rows:
        pdf.text(58, y, desc, font="F1", size=10, rgb=dark)
        pdf.text(345, y, qty, font="F1", size=9.5, rgb=dark, align="right")
        pdf.text(440, y, price, font="F3", size=9.5, rgb=dark, align="right")
        pdf.text(537, y, sub, font="F3", size=9.5, rgb=dark, align="right")
        pdf.line(48, y + 10, 547, y + 10)
        y += 30

    y += 16
    pdf.text(350, y, "Subtotal:", font="F1", size=10, rgb=muted)
    pdf.text(537, y, "Rp 4.500.000", font="F3", size=10, rgb=dark, align="right")
    y += 20
    pdf.text(350, y, "PPN (11%):", font="F1", size=10, rgb=muted)
    pdf.text(537, y, "Rp 495.000", font="F3", size=10, rgb=dark, align="right")
    y += 14
    pdf.rect(340, y, 207, 32, fill_rgb=teal)
    pdf.text(352, y + 20, "TOTAL TAGIHAN", font="F2", size=10.5, rgb=(1, 1, 1))
    pdf.text(537, y + 20, "Rp 4.995.000", font="F3", size=11, rgb=(1, 1, 1), align="right")

    pdf.text(48, 752, "Transfer ke Bank Mandiri Cab. Tanjung Priok a.n. PT Nusantara Logistik Sejahtera", font="F1", size=9, rgb=muted)
    pdf.text(48, 767, "No. Rekening: 120-00-9845120-4. Mohon cantumkan nomor faktur saat transfer.", font="F1", size=9, rgb=muted)
    pdf.save(path)


def build_inv_03_png(path: Path) -> None:
    """Crisp European invoice PNG (EUR, comma decimal 1.844,50 €)."""
    W, H = 1000, 1400
    img = Image.new("RGB", (W, H), (255, 255, 255))
    draw = ImageDraw.Draw(img)

    f_title = load_font("segoeuib.ttf", 36)
    f_h2 = load_font("segoeuib.ttf", 22)
    f_bold = load_font("segoeuib.ttf", 18)
    f_reg = load_font("segoeui.ttf", 17)
    f_small = load_font("segoeui.ttf", 14)
    f_mono = load_font("consola.ttf", 17)
    f_mono_b = load_font("consolab.ttf", 20)

    slate = (30, 41, 59)
    accent = (79, 70, 229)
    muted = (100, 116, 139)
    light_bg = (241, 245, 249)
    border = (203, 213, 225)

    # Top accent strip
    draw.rectangle([0, 0, W, 16], fill=accent)

    # Header
    draw.text((70, 62), "Atelier Meridian GmbH", font=f_title, fill=slate)
    draw.text((70, 112), "Torstrasse 142, 10119 Berlin, Germany", font=f_small, fill=muted)
    draw.text((70, 134), "USt-IdNr: DE319842710  |  accounts@ateliermeridian.example", font=f_small, fill=muted)
    draw_right(draw, W - 70, 68, "INVOICE / RECHNUNG", f_h2, accent)

    draw.line([(70, 180), (W - 70, 180)], fill=border, width=2)

    # Bill to & meta
    draw.text((70, 210), "BILLED TO", font=f_small, fill=muted)
    draw.text((70, 236), "PT Maju Bersama Digital", font=f_bold, fill=slate)
    draw.text((70, 264), "Jl. Jenderal Sudirman Kav. 52", font=f_reg, fill=muted)
    draw.text((70, 288), "Jakarta Selatan 12190, Indonesia", font=f_reg, fill=muted)

    meta = [
        ("Invoice No.:", "AMG-2026-4419"),
        ("Issue Date:", "22.06.2026"),
        ("Due Date:", "21.07.2026"),
        ("Currency:", "EUR (€)"),
    ]
    y = 210
    for lbl, val in meta:
        draw.text((585, y), lbl, font=f_bold, fill=muted)
        draw_right(draw, W - 70, y + 2, val, f_mono, slate)
        y += 32

    # Table header
    draw.rectangle([70, 380, W - 70, 426], fill=light_bg)
    draw.text((88, 392), "Service Description", font=f_bold, fill=slate)
    draw_right(draw, 630, 392, "Hours", f_bold, slate)
    draw_right(draw, 775, 392, "Rate", f_bold, slate)
    draw_right(draw, W - 88, 392, "Line Total", f_bold, slate)

    rows = [
        ("Brand Identity Refresh & Typography System", "10", "120,00 €", "1.200,00 €"),
        ("Design Token Audit & Component Spec", "5", "90,00 €", "450,00 €"),
    ]
    y = 452
    for desc, hrs, rate, tot in rows:
        draw.text((88, y), desc, font=f_reg, fill=slate)
        draw_right(draw, 630, y + 2, hrs, f_mono, slate)
        draw_right(draw, 775, y + 2, rate, f_mono, slate)
        draw_right(draw, W - 88, y + 2, tot, f_mono, slate)
        draw.line([(70, y + 40), (W - 70, y + 40)], fill=border, width=1)
        y += 58

    # Totals (with discount & 19% VAT)
    y += 28
    totals = [
        ("Subtotal:", "1.650,00 €"),
        ("Returning Client Discount:", "-100,00 €"),
        ("Net Amount:", "1.550,00 €"),
        ("VAT (19%):", "294,50 €"),
    ]
    for lbl, val in totals:
        draw.text((575, y), lbl, font=f_reg, fill=muted)
        draw_right(draw, W - 88, y + 2, val, f_mono, slate)
        y += 32

    y += 12
    draw.rectangle([555, y, W - 70, y + 58], fill=slate)
    draw.text((578, y + 17), "TOTAL DUE", font=f_bold, fill=(255, 255, 255))
    draw_right(draw, W - 88, y + 17, "1.844,50 €", f_mono_b, (255, 255, 255))

    draw.text((70, 1260), "IBAN: DE89 3704 0044 0532 0130 00  |  BIC: COBADEFFXXX", font=f_small, fill=muted)
    draw.text((70, 1286), "Thank you for your business. Please quote AMG-2026-4419 with your remittance.", font=f_small, fill=muted)
    img.save(path, "PNG")


def build_inv_04_pdf(path: Path) -> None:
    """Incomplete PDF invoice: NO due_date and NO currency anywhere."""
    pdf = SimplePDF()
    charcoal = (0.18, 0.19, 0.22)
    muted = (0.45, 0.47, 0.50)

    pdf.text(48, 66, "BrightPixel Creative Studio", font="F2", size=18, rgb=charcoal)
    pdf.text(48, 84, "Suite 4B, Innovation Park  |  hello@brightpixel.example", font="F1", size=9.5, rgb=muted)
    pdf.text(547, 66, "INVOICE", font="F2", size=18, rgb=charcoal, align="right")
    pdf.line(48, 104, 547, 104, rgb=(0.25, 0.27, 0.30), width=1.2)

    pdf.text(48, 134, "Client:", font="F2", size=9.5, rgb=muted)
    pdf.text(48, 150, "Aurora Retail Group", font="F2", size=11, rgb=charcoal)
    pdf.text(48, 166, "Attn: Marketing Operations", font="F1", size=9.5, rgb=muted)

    # Deliberately omit due_date (only vague terms) and omit all currency cues
    pdf.text(350, 134, "Invoice #:", font="F2", size=9.5, rgb=muted)
    pdf.text(547, 134, "BP-2026-019", font="F3", size=10, rgb=charcoal, align="right")
    pdf.text(350, 152, "Date:", font="F2", size=9.5, rgb=muted)
    pdf.text(547, 152, "August 19, 2026", font="F3", size=10, rgb=charcoal, align="right")
    pdf.text(350, 170, "Terms:", font="F2", size=9.5, rgb=muted)
    pdf.text(547, 170, "Upon receipt", font="F1", size=9.5, rgb=charcoal, align="right")

    pdf.rect(48, 224, 499, 24, fill_rgb=(0.94, 0.94, 0.95))
    pdf.text(58, 240, "Deliverable", font="F2", size=9.5, rgb=charcoal)
    pdf.text(537, 240, "Amount", font="F2", size=9.5, rgb=charcoal, align="right")

    items = [
        ("Landing Page UI Design Sprint (Phase 1)", "600.00"),
        ("Custom Vector Icon Pack (24 icons)", "250.00"),
    ]
    y = 274
    for desc, amt in items:
        pdf.text(58, y, desc, font="F1", size=10, rgb=charcoal)
        pdf.text(537, y, amt, font="F3", size=10, rgb=charcoal, align="right")
        pdf.line(48, y + 10, 547, y + 10)
        y += 30

    y += 16
    pdf.text(390, y, "Total:", font="F2", size=11, rgb=charcoal)
    pdf.text(537, y, "850.00", font="F3", size=11.5, rgb=charcoal, align="right")

    pdf.text(48, 760, "Notes: Bank details will be confirmed via email upon invoice approval.", font="F1", size=8.5, rgb=muted)
    pdf.save(path)


def build_inv_05_txt(path: Path) -> None:
    """Plain-text invoice email export with missing invoice_number ('N/A' trap)."""
    content = """\
====================================================================
                      BILLING STATEMENT (TEXT)
====================================================================
From:    Kestrel Data Advisory Pte. Ltd.
         10 Anson Road, #18-04 International Plaza, Singapore 079903
         billing@kestreladvisory.example

To:      PT Maju Bersama Digital
         Finance & Procurement Department

Invoice Number:  N/A (not yet assigned by accounting)
Issued Date:     September 3, 2026
Payment Due:     September 17, 2026
Currency:        SGD
--------------------------------------------------------------------
ITEMS
--------------------------------------------------------------------
1. Data Pipeline Architecture Review (12 hrs @ SGD 150.00)  SGD 1,800.00
2. Executive Summary & Remediation Roadmap                  SGD   600.00
--------------------------------------------------------------------
Subtotal:                                                   SGD 2,400.00
GST (9%):                                                   SGD   216.00
====================================================================
TOTAL PAYABLE:                                              SGD 2,616.00
====================================================================
Please remit payment via FAST / GIRO within 14 days of issue date.
"""
    path.write_text(content, encoding="utf-8")


def build_inv_06_txt(path: Path) -> None:
    """Messy simulated raw OCR / broken copy-paste text dump (Indonesian, IDR)."""
    content = """\
***  CV   SINAR   TEKNIK   ABADI  ***
Jl. Industri Raya No 7B  -  Bekasi   Timur   telp: 021-8899-4412
----------------------------------------------------
FAKTUR PENJUALAN  //  salinan arsip

Kepada Yth:  PT  Sentosa  Properti
lnvoice  N0  :   STA-9921/X       |   Tgl   :  28-10-2026
Jatuh  Tempo :   11-11-2026       |   Status:  BELUM LUNAS

Kode  |  Nama Barang             | Qty |   Harga       |  Jumlah
------+--------------------------+-----+---------------+-------------
MTR1  |  Kabel NYM 3x2.5mm 50m   |  4  | Rp   275.000  | Rp 1.100.000
SW09  |  Saklar Seri Broco       | 20  | Rp    30.000  | Rp   600.000
      |                          |     |               |
   Subtota1   Barang ...........              Rp 1.700.000
   Biaya Kirim / Ongkir ........              Rp   150.000
   -------------------------------------------------------
   TOTAL  KESELURUHAN  (IDR)  :               Rp 1.850.000
   =======================================================
catatan: barang yg sdh dibeli tdk dpt dikembalikan tanpa konfirmasi.
trf BCA 542-091-8821 a/n CV Sinar Teknik Abadi
"""
    path.write_text(content, encoding="utf-8")


def _apply_scan_effects(
    img: Image.Image,
    rng: random.Random,
    angle: float,
    blur_radius: float,
    noise_strength: int,
    bg_color: tuple[int, int, int],
) -> Image.Image:
    """Add realistic paper tint gradient, speckle noise, mild blur, and skew."""
    w, h = img.size

    # Fast subtle lighting gradient + scanner grain using Pillow primitives
    grad = Image.new("L", (w, h), 255)
    gdraw = ImageDraw.Draw(grad)
    for x in range(0, w, 4):
        shade = int(255 - 12 * (x / w))
        gdraw.rectangle([x, 0, x + 3, h], fill=shade)
    grad_rgb = Image.merge("RGB", (grad, grad, grad))
    img = Image.blend(img, grad_rgb, alpha=0.06)

    noise = Image.effect_noise((w, h), float(noise_strength * 2.2)).convert("RGB")
    img = Image.blend(img, noise, alpha=0.055)

    # Occasional tiny dust specks
    draw = ImageDraw.Draw(img)
    for _ in range(220):
        sx = rng.randint(0, w - 1)
        sy = rng.randint(0, h - 1)
        val = rng.randint(80, 170)
        draw.point((sx, sy), fill=(val, val, val))

    if blur_radius > 0:
        img = img.filter(ImageFilter.GaussianBlur(radius=blur_radius))

    return img.rotate(angle, resample=Image.Resampling.BICUBIC, expand=False, fillcolor=bg_color)


def build_inv_07_png(path: Path) -> None:
    """Messy scanned invoice PNG: skewed, paper grain, blur, translucent PAID stamp."""
    W, H = 1000, 1380
    paper = (246, 243, 234)
    img = Image.new("RGB", (W, H), paper)
    draw = ImageDraw.Draw(img)

    f_title = load_font("arialbd.ttf", 34)
    f_h2 = load_font("arialbd.ttf", 22)
    f_bold = load_font("arialbd.ttf", 17)
    f_reg = load_font("arial.ttf", 17)
    f_small = load_font("arial.ttf", 14)
    f_mono = load_font("cour.ttf", 17)
    f_mono_b = load_font("courbd.ttf", 20)

    ink = (32, 34, 38)
    muted = (92, 95, 102)

    draw.text((75, 78), "SUMMIT OFFICE SUPPLIES LLC", font=f_title, fill=ink)
    draw.text((75, 122), "812 Commerce Pkwy, Denver, CO 80202, USA", font=f_small, fill=muted)
    draw.text((75, 142), "Tel: (303) 555-0182  |  ar@summitofficesupplies.example", font=f_small, fill=muted)
    draw_right(draw, W - 75, 84, "INVOICE", f_h2, ink)

    draw.line([(75, 178), (W - 75, 178)], fill=ink, width=2)

    draw.text((75, 205), "BILL TO:", font=f_bold, fill=muted)
    draw.text((75, 232), "PT Maju Bersama Digital", font=f_bold, fill=ink)
    draw.text((75, 256), "Procurement Office - Jakarta", font=f_reg, fill=muted)

    meta = [
        ("Invoice #:", "SOS-77412"),
        ("Invoice Date:", "Nov 15, 2026"),
        ("Due Date:", "Dec 15, 2026"),
        ("Terms:", "Net 30"),
    ]
    y = 205
    for lbl, val in meta:
        draw.text((590, y), lbl, font=f_bold, fill=muted)
        draw_right(draw, W - 75, y + 1, val, f_mono, ink)
        y += 30

    # Table
    draw.rectangle([75, 360, W - 75, 402], fill=(228, 224, 214), outline=ink, width=1)
    draw.text((90, 372), "Item Description", font=f_bold, fill=ink)
    draw_right(draw, 610, 372, "Qty", f_bold, ink)
    draw_right(draw, 755, 372, "Unit", f_bold, ink)
    draw_right(draw, W - 90, 372, "Total", f_bold, ink)

    rows = [
        ("Ergonomic Mesh Task Chair (Model E-40)", "2", "$185.00", "$370.00"),
        ("Adjustable Standing Desk Converter", "1", "$210.00", "$210.00"),
        ("Standard Ground Freight & Handling", "1", "$25.00", "$25.00"),
    ]
    y = 426
    for desc, qty, unit, tot in rows:
        draw.text((90, y), desc, font=f_reg, fill=ink)
        draw_right(draw, 610, y + 1, qty, f_mono, ink)
        draw_right(draw, 755, y + 1, unit, f_mono, ink)
        draw_right(draw, W - 90, y + 1, tot, f_mono, ink)
        draw.line([(75, y + 36), (W - 75, y + 36)], fill=(185, 180, 170), width=1)
        y += 52

    y += 28
    draw.text((590, y), "Subtotal:", font=f_reg, fill=muted)
    draw_right(draw, W - 90, y + 1, "$605.00", f_mono, ink)
    y += 32
    draw.text((590, y), "Sales Tax (8%):", font=f_reg, fill=muted)
    draw_right(draw, W - 90, y + 1, "$48.40", f_mono, ink)
    y += 42
    draw.rectangle([575, y - 8, W - 75, y + 42], outline=ink, width=2)
    draw.text((590, y + 7), "TOTAL AMOUNT DUE:", font=f_bold, fill=ink)
    draw_right(draw, W - 90, y + 6, "$653.40", f_mono_b, ink)

    draw.text((75, 1210), "Remit check or ACH to Summit Office Supplies LLC. Questions? Call (303) 555-0182.", font=f_small, fill=muted)

    # Translucent angled "PAID" rubber stamp near bottom-left of total box
    stamp_layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    s_draw = ImageDraw.Draw(stamp_layer)
    f_stamp = load_font("arialbd.ttf", 64)
    f_stamp_s = load_font("arialbd.ttf", 20)
    box = [250, 740, 565, 870]
    stamp_red = (185, 32, 32, 110)
    s_draw.rounded_rectangle(box, radius=10, outline=stamp_red, width=6)
    s_draw.text((318, 755), "PAID", font=f_stamp, fill=stamp_red)
    s_draw.text((302, 830), "RECEIVED NOV 2026", font=f_stamp_s, fill=stamp_red)
    stamp_layer = stamp_layer.rotate(16, resample=Image.Resampling.BICUBIC, center=(405, 805))
    img = Image.alpha_composite(img.convert("RGBA"), stamp_layer).convert("RGB")

    rng = random.Random(42)
    img = _apply_scan_effects(
        img, rng=rng, angle=-2.8, blur_radius=0.65, noise_strength=9, bg_color=(218, 214, 206)
    )
    img.save(path, "PNG")


def build_inv_08_png(path: Path) -> None:
    """Hard messy & incomplete scan: prominent PO trap + ink-smudged Tax & Total -> total_amount=null."""
    W, H = 1000, 1380
    paper = (242, 240, 235)
    img = Image.new("RGB", (W, H), paper)
    draw = ImageDraw.Draw(img)

    f_title = load_font("timesbd.ttf", 34)
    f_h2 = load_font("arialbd.ttf", 22)
    f_bold = load_font("arialbd.ttf", 17)
    f_reg = load_font("arial.ttf", 17)
    f_small = load_font("arial.ttf", 14)
    f_mono = load_font("cour.ttf", 16)
    f_mono_b = load_font("courbd.ttf", 19)

    ink = (42, 44, 48)
    muted = (96, 98, 102)

    # Header with dense metadata & prominent PO number trap
    draw.text((75, 72), "Harborline Freight Co.", font=f_title, fill=ink)
    draw.text((75, 114), "Pier 14 Logistics Terminal, Seattle, WA 98134", font=f_small, fill=muted)
    draw.text((75, 134), "Ref Dept: Ocean Cargo  |  Inv No: HBR-308B  |  Date: 2026-11-29", font=f_small, fill=ink)

    # Prominent PO box in top right (distractor!)
    draw.rectangle([660, 68, W - 75, 148], fill=(230, 228, 222), outline=ink, width=2)
    draw.text((678, 80), "PURCHASE ORDER #", font=f_small, fill=muted)
    draw.text((678, 104), "PO-55102", font=f_h2, fill=ink)

    draw.line([(75, 175), (W - 75, 175)], fill=ink, width=2)

    # Consignee / Buyer (no due_date anywhere on the document)
    draw.text((75, 200), "CONSIGNEE / BILL TO:", font=f_bold, fill=muted)
    draw.text((75, 226), "PT Maju Bersama Digital", font=f_bold, fill=ink)
    draw.text((75, 250), "Customs & Import Division, Jakarta", font=f_reg, fill=muted)
    draw.text((585, 200), "Currency: USD", font=f_bold, fill=ink)
    draw.text((585, 228), "Shipment Ref: SEA-8841", font=f_reg, fill=muted)

    # Table
    draw.rectangle([75, 325, W - 75, 366], fill=(224, 222, 216), outline=ink, width=1)
    draw.text((90, 336), "Freight Charge Description", font=f_bold, fill=ink)
    draw_right(draw, W - 90, 336, "Amount (USD)", f_bold, ink)

    rows = [
        ("LCL Container Freight (Seattle -> Tanjung Priok)", "USD 680.00"),
        ("Port Handling & Documentation Fee", "USD 240.00"),
    ]
    y = 392
    for desc, amt in rows:
        draw.text((90, y), desc, font=f_reg, fill=ink)
        draw_right(draw, W - 90, y + 1, amt, f_mono, ink)
        draw.line([(75, y + 36), (W - 75, y + 36)], fill=(185, 183, 178), width=1)
        y += 54

    # Summary: Subtotal is visible, Tax/Surcharge & TOTAL DUE will be obliterated by ink smudge!
    y += 28
    draw.text((470, y), "Subtotal:", font=f_reg, fill=ink)
    draw_right(draw, W - 90, y + 1, "USD 920.00", f_mono, ink)

    y += 54
    tax_y = y
    draw.text((470, tax_y), "Fuel Surcharge & Tax:", font=f_reg, fill=ink)
    draw_right(draw, W - 90, tax_y + 1, "USD 147.20", f_mono, ink)

    y += 50
    tot_y = y
    draw.rectangle([455, tot_y - 10, W - 75, tot_y + 42], outline=ink, width=2)
    draw.text((470, tot_y + 6), "TOTAL DUE:", font=f_bold, fill=ink)
    draw_right(draw, W - 90, tot_y + 5, "USD 1,067.20", f_mono_b, ink)

    # Faint horizontal scanner fold crease across middle
    draw.line([(0, 710), (W, 722)], fill=(180, 176, 170), width=3)

    # Heavy 100%-opaque dark ink blotch completely obliterating BOTH
    # the Tax/Surcharge figure AND the TOTAL DUE figure (so total_amount is genuinely unreadable/uncomputable)
    smudge = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    sd = ImageDraw.Draw(smudge)
    rng = random.Random(88)
    # Solid opaque core covering x=730..945, y=tax_y-6..tot_y+46 (well clear of Subtotal above!)
    sd.rounded_rectangle([735, tax_y - 6, 940, tot_y + 42], radius=22, fill=(18, 16, 17, 255))
    blotches = [
        (720, tax_y - 8, 950, tax_y + 36, (20, 18, 19, 255)),
        (715, tot_y - 14, 955, tot_y + 48, (16, 15, 16, 255)),
        (750, tax_y + 10, 935, tot_y + 18, (22, 20, 21, 255)),
    ]
    for x0, y0, x1, y1, col in blotches:
        sd.ellipse([x0, y0, x1, y1], fill=col)
    # Irregular outer splatter edges for realism (keeping top edge clear of Subtotal)
    for _ in range(36):
        cx = rng.randint(725, 950)
        cy = rng.randint(tax_y + 4, tot_y + 46)
        rx = rng.randint(14, 38)
        ry = rng.randint(10, 24)
        sd.ellipse([cx - rx, cy - ry, cx + rx, cy + ry], fill=(22, 20, 21, 255))
    smudge = smudge.filter(ImageFilter.GaussianBlur(radius=1.0))
    # Re-stamp solid opaque core over digits after blur so zero digit pixels bleed through
    sd_core = ImageDraw.Draw(smudge)
    sd_core.rounded_rectangle([742, tax_y - 2, 932, tot_y + 36], radius=16, fill=(18, 16, 17, 255))
    img = Image.alpha_composite(img.convert("RGBA"), smudge).convert("RGB")

    img = _apply_scan_effects(
        img, rng=rng, angle=2.3, blur_radius=0.8, noise_strength=11, bg_color=(212, 210, 206)
    )
    img.save(path, "PNG")


def build_inv_09_pdf(path: Path) -> None:
    """Ambiguous-date & multi-total corporate invoice (EN, USD, cross-border).

    Tests two realistic edge cases:
    1. Numeric date '04/07/2026' with no country/locale clues (could be Apr 7 or Jul 4) -> null.
    2. Multiple totals (Subtotal, Invoice Total, Less Deposit, Less Credit Note, Balance Due).
    """
    pdf = SimplePDF()
    slate = (0.14, 0.18, 0.25)
    accent = (0.18, 0.34, 0.56)
    muted = (0.43, 0.46, 0.52)
    dark = (0.12, 0.14, 0.18)

    pdf.rect(0, 0, 595, 84, fill_rgb=slate)
    pdf.text(48, 38, "Meridian Crest Advisory", font="F2", size=18, rgb=(1, 1, 1))
    pdf.text(48, 57, "Global Consulting Division  |  Cross-border Settlement in USD", font="F1", size=9.5, rgb=(0.82, 0.87, 0.94))
    pdf.text(48, 71, "accounts@meridiancrest.example", font="F1", size=9, rgb=(0.82, 0.87, 0.94))
    pdf.text(547, 48, "INVOICE", font="F2", size=20, rgb=(1, 1, 1), align="right")

    # Buyer & ambiguous metadata (deliberately no country/address indicating US vs EU/APAC date order)
    pdf.text(48, 122, "BILL TO", font="F2", size=9, rgb=muted)
    pdf.text(48, 140, "PT Maju Bersama Digital", font="F2", size=11, rgb=dark)
    pdf.text(48, 156, "Enterprise Transformation Office", font="F1", size=9.5, rgb=muted)

    meta_rows = [
        ("Invoice Number:", "MCA-2026-884"),
        ("Invoice Date:", "04/07/2026"),
        ("Payment Terms:", "Net 14 from invoice date"),
        ("Settlement Currency:", "USD"),
    ]
    y = 122
    for label, val in meta_rows:
        pdf.text(320, y, label, font="F2", size=9.5, rgb=muted)
        pdf.text(547, y, val, font="F3", size=9.5, rgb=dark, align="right")
        y += 18

    # Line items
    pdf.rect(48, 218, 499, 26, fill_rgb=(0.93, 0.95, 0.98))
    pdf.text(58, 235, "Milestone / Deliverable", font="F2", size=9.5, rgb=accent)
    pdf.text(537, 235, "Amount (USD)", font="F2", size=9.5, rgb=accent, align="right")

    items = [
        ("Phase 2 Architecture Blueprint & Security Review", "$2,800.00"),
        ("Data Governance Workshop & Executive Handover", "$1,400.00"),
    ]
    y = 268
    for desc, amt in items:
        pdf.text(58, y, desc, font="F1", size=10, rgb=dark)
        pdf.text(537, y, amt, font="F3", size=10, rgb=dark, align="right")
        pdf.line(48, y + 10, 547, y + 10)
        y += 30

    # Multi-total summary with deposit & credit note deductions
    y += 16
    summary_rows = [
        ("Subtotal:", "$4,200.00", "F1", muted),
        ("Service Tax (10%):", "$420.00", "F1", muted),
        ("Invoice Total:", "$4,620.00", "F2", dark),
        ("Less: Advance Deposit Paid (Ref #DEP-114):", "-$1,500.00", "F1", muted),
        ("Less: Prior Credit Note (CN-019):", "-$120.00", "F1", muted),
    ]
    for label, val, font_name, col in summary_rows:
        pdf.text(252, y, label, font=font_name, size=9.5, rgb=col)
        pdf.text(537, y, val, font="F3", size=10, rgb=dark, align="right")
        y += 20

    y += 10
    pdf.rect(252, y, 295, 34, fill_rgb=accent)
    pdf.text(266, y + 21, "BALANCE DUE (PAYABLE)", font="F2", size=10.5, rgb=(1, 1, 1))
    pdf.text(537, y + 21, "$3,000.00", font="F3", size=11.5, rgb=(1, 1, 1), align="right")

    pdf.text(48, 754, "Please remit the remaining Balance Due only; prior deposit and credit note have been applied.", font="F1", size=8.5, rgb=muted)
    pdf.text(48, 769, "Reference: MCA-2026-884  |  International SWIFT Wire Transfer.", font="F1", size=8.5, rgb=muted)
    pdf.save(path)


def build_inv_10_png(path: Path) -> None:
    """Heavily degraded low-res fax/phone scan with manual red-ink total revision.

    Tests two realistic real-world failure modes:
    1. Low-DPI fax/JPEG compression + blur + uneven shadow + horizontal scanlines.
    2. Printed total crossed out with a manual revision written beside it.
    """
    W, H = 1000, 1380
    paper = (239, 236, 228)
    img = Image.new("RGB", (W, H), paper)
    draw = ImageDraw.Draw(img)

    f_title = load_font("arialbd.ttf", 32)
    f_h2 = load_font("arialbd.ttf", 21)
    f_bold = load_font("arialbd.ttf", 17)
    f_reg = load_font("arial.ttf", 17)
    f_small = load_font("arial.ttf", 14)
    f_mono = load_font("courbd.ttf", 18)
    f_mono_b = load_font("courbd.ttf", 20)
    f_rev = load_font("segoesc.ttf", 25)  # handwritten-style font on Windows (falls back gracefully)

    ink = (28, 28, 30)
    muted = (82, 82, 86)

    draw.text((72, 74), "CV BERKAH MAKMUR JAYA", font=f_title, fill=ink)
    draw.text((72, 114), "Jl. Raya Kalimalang No. 48, Bekasi 17145", font=f_small, fill=muted)
    draw.text((72, 134), "Telp: 021-8842-7710  |  admin@berkahmakmur.example", font=f_small, fill=muted)
    draw_right(draw, W - 72, 80, "NOTA / FAKTUR", f_h2, ink)

    draw.line([(72, 170), (W - 72, 170)], fill=ink, width=2)

    draw.text((72, 198), "Kepada:", font=f_bold, fill=muted)
    draw.text((72, 224), "PT Maju Bersama Digital", font=f_bold, fill=ink)
    draw.text((72, 248), "Divisi Operasional - Jakarta", font=f_reg, fill=muted)

    meta = [
        ("No. Faktur:", "BMJ-860B/XI"),
        ("Tanggal:", "08 Nov 2026"),
        ("Jatuh Tempo:", "22 Nov 2026"),
        ("Mata Uang:", "IDR"),
    ]
    y = 198
    for lbl, val in meta:
        draw.text((575, y), lbl, font=f_bold, fill=muted)
        draw_right(draw, W - 72, y + 1, val, f_mono, ink)
        y += 30

    # Table
    draw.rectangle([72, 355, W - 72, 396], fill=(222, 219, 210), outline=ink, width=1)
    draw.text((88, 366), "Deskripsi Barang", font=f_bold, fill=ink)
    draw_right(draw, 610, 366, "Qty", f_bold, ink)
    draw_right(draw, 760, 366, "Harga", f_bold, ink)
    draw_right(draw, W - 88, 366, "Jumlah", f_bold, ink)

    rows = [
        ("Kertas A4 80gsm (Dus isi 5 Rim)", "6", "Rp 240.000", "Rp 1.440.000"),
        ("Tinta Printer Hitam Botol 100ml", "4", "Rp 110.000", "Rp 440.000"),
    ]
    y = 420
    for desc, qty, price, amt in rows:
        draw.text((88, y), desc, font=f_reg, fill=ink)
        draw_right(draw, 610, y + 1, qty, f_mono, ink)
        draw_right(draw, 760, y + 1, price, f_mono, ink)
        draw_right(draw, W - 88, y + 1, amt, f_mono, ink)
        draw.line([(72, y + 36), (W - 72, y + 36)], fill=(182, 179, 172), width=1)
        y += 52

    y += 30
    draw.text((560, y), "Subtotal:", font=f_reg, fill=muted)
    draw_right(draw, W - 88, y + 1, "Rp 1.880.000", f_mono, ink)

    y += 42
    tot_y = y
    draw.rectangle([545, tot_y - 8, W - 72, tot_y + 42], outline=ink, width=2)
    draw.text((560, tot_y + 7), "TOTAL TAGIHAN:", font=f_bold, fill=ink)
    draw_right(draw, W - 88, tot_y + 6, "Rp 1.880.000", f_mono_b, ink)

    # Manual red-ink pen strikethrough + revised total below box (realistic SME revision)
    pen_red = (176, 36, 36)
    draw.line([(740, tot_y + 22), (918, tot_y + 10)], fill=pen_red, width=4)
    draw.line([(744, tot_y + 12), (915, tot_y + 24)], fill=pen_red, width=3)
    draw.text((465, tot_y + 56), "* Diskon pelanggan tetap -Rp 200.000", font=f_rev, fill=pen_red)
    draw.text((555, tot_y + 92), "TOTAL REVISI: Rp 1.680.000", font=f_rev, fill=pen_red)

    draw.text((72, 1215), "Transfer BCA 391-002-7745 a.n. CV Berkah Makmur Jaya", font=f_small, fill=muted)

    # Heavy real-world fax / poor phone-camera photo degradation
    rng = random.Random(101)

    # 1. Translucent coffee/water stain ring overlapping right side of total area
    stain_layer = Image.new("RGBA", (W, H), (140, 105, 70, 0))
    st_draw = ImageDraw.Draw(stain_layer)
    # Outer ring + faint interior wash
    st_draw.ellipse([545, 515, 865, 825], fill=(150, 118, 82, 38), outline=(118, 82, 48, 105), width=8)
    st_draw.ellipse([553, 523, 857, 817], outline=(136, 98, 62, 65), width=4)
    stain_layer = stain_layer.filter(ImageFilter.GaussianBlur(radius=2.8))
    img = Image.alpha_composite(img.convert("RGBA"), stain_layer).convert("RGB")

    # 2. Crumpled paper fold creases (horizontal + vertical fold shadow bands)
    crease_layer = Image.new("RGBA", (W, H), (140, 138, 132, 0))
    cdraw = ImageDraw.Draw(crease_layer)
    cdraw.line([(0, 470), (W, 495)], fill=(65, 63, 58, 85), width=8)
    cdraw.line([(0, 478), (W, 503)], fill=(255, 252, 245, 85), width=5)
    cdraw.line([(360, 0), (415, H)], fill=(75, 72, 66, 65), width=7)
    cdraw.line([(368, 0), (423, H)], fill=(255, 253, 248, 70), width=4)
    crease_layer = crease_layer.filter(ImageFilter.GaussianBlur(radius=2.5))
    img = Image.alpha_composite(img.convert("RGBA"), crease_layer).convert("RGB")

    # 3. Strong uneven lighting: dark shadow across right/bottom + soft phone flash glare near top-right
    light = Image.new("RGB", (W, H), (238, 236, 230))
    ldraw = ImageDraw.Draw(light)
    for step in range(0, W + H, 10):
        ratio = max(0.0, (step - 720) / (W + H - 720))
        shade = int(242 - 125 * ratio)
        ldraw.line([(step, 0), (0, step)], fill=(shade, shade, shade), width=12)
    # Use matching white RGB with 0 alpha so blur produces clean natural flash glare (no dark ring)
    glare = Image.new("RGBA", (W, H), (255, 255, 250, 0))
    gdraw = ImageDraw.Draw(glare)
    gdraw.ellipse([545, 125, 965, 365], fill=(255, 255, 250, 108))
    glare = glare.filter(ImageFilter.GaussianBlur(radius=42))
    img = Image.blend(img, light, alpha=0.42)
    img = Image.alpha_composite(img.convert("RGBA"), glare).convert("RGB")

    # 4. Printer / fax horizontal dropout streaks (faint white & dark lines)
    fdraw = ImageDraw.Draw(img)
    for ly in (156, 332, 608, 668, 706, 882):
        col = (232, 230, 224) if ly % 4 == 0 else (168, 165, 158)
        fdraw.line([(0, ly), (W, ly)], fill=col, width=2)

    # 5. Stronger scanner grain, salt-and-pepper specks, blur, and perspective tilt
    noise = Image.effect_noise((W, H), 50.0).convert("RGB")
    img = Image.blend(img, noise, alpha=0.14)
    sdraw = ImageDraw.Draw(img)
    for _ in range(950):
        sx = rng.randint(0, W - 1)
        sy = rng.randint(0, H - 1)
        val = rng.randint(40, 130) if rng.random() < 0.6 else rng.randint(215, 250)
        sdraw.rectangle([sx, sy, min(sx + 1, W - 1), min(sy + 1, H - 1)], fill=(val, val, val))

    img = img.filter(ImageFilter.GaussianBlur(radius=1.05))

    # 6. Perspective tilt (simulating angled phone camera shot)
    img = img.transform(
        (W, H),
        Image.Transform.QUAD,
        data=(-35, -20, 45, H + 15, W + 25, H - 30, W - 25, 35),
        resample=Image.Resampling.BICUBIC,
        fillcolor=(168, 166, 160),
    )

    # 7. Aggressive low-DPI downscale + heavy JPEG compression (WhatsApp/fax look)
    small = img.resize((int(W * 0.54), int(H * 0.54)), resample=Image.Resampling.BILINEAR)
    buf = BytesIO()
    small.save(buf, format="JPEG", quality=22)
    buf.seek(0)
    compressed = Image.open(buf).convert("RGB")
    img = compressed.resize((W, H), resample=Image.Resampling.BILINEAR)
    img.save(path, "PNG")


# ---------------------------------------------------------------------------
# Ground truth definition & runner
# ---------------------------------------------------------------------------
EXPECTED_RECORDS: list[dict[str, Any]] = [
    {
        "file": "inv_01_clean_corporate.pdf",
        "category": "clean",
        "notes": "Standard English corporate SaaS PDF with subtotal, 10% tax, and grand total.",
        "expected": {
            "invoice_number": "INV-2026-0101",
            "invoice_date": "2026-03-01",
            "due_date": "2026-03-31",
            "vendor_name": "Northstar Cloud Systems Inc.",
            "total_amount": 1320.0,
            "currency": "USD",
        },
    },
    {
        "file": "inv_02_indonesian_idr.pdf",
        "category": "clean_localized",
        "notes": "Indonesian Faktur PDF using dot thousand separators (Rp 4.995.000) and Indonesian month names.",
        "expected": {
            "invoice_number": "FKT/NLS/2026/05-088",
            "invoice_date": "2026-05-14",
            "due_date": "2026-06-13",
            "vendor_name": "PT Nusantara Logistik Sejahtera",
            "total_amount": 4995000.0,
            "currency": "IDR",
        },
    },
    {
        "file": "inv_03_european_eur.png",
        "category": "clean_image",
        "notes": "Crisp European PNG invoice with discount, 19% VAT, and comma decimal separator (1.844,50 €).",
        "expected": {
            "invoice_number": "AMG-2026-4419",
            "invoice_date": "2026-06-22",
            "due_date": "2026-07-21",
            "vendor_name": "Atelier Meridian GmbH",
            "total_amount": 1844.5,
            "currency": "EUR",
        },
    },
    {
        "file": "inv_04_incomplete_missing_fields.pdf",
        "category": "incomplete",
        "notes": "No due date (only 'Upon receipt') and no currency symbol/code anywhere; both must be null.",
        "expected": {
            "invoice_number": "BP-2026-019",
            "invoice_date": "2026-08-19",
            "due_date": None,
            "vendor_name": "BrightPixel Creative Studio",
            "total_amount": 850.0,
            "currency": None,
        },
    },
    {
        "file": "inv_05_text_email_receipt.txt",
        "category": "incomplete_text",
        "notes": "Plain-text invoice statement where invoice number says 'N/A (not yet assigned)' -> must be null.",
        "expected": {
            "invoice_number": None,
            "invoice_date": "2026-09-03",
            "due_date": "2026-09-17",
            "vendor_name": "Kestrel Data Advisory Pte. Ltd.",
            "total_amount": 2616.0,
            "currency": "SGD",
        },
    },
    {
        "file": "inv_06_messy_ocr_text.txt",
        "category": "messy_text",
        "notes": "Simulated messy OCR / copy-paste dump with typos ('lnvoice N0', 'Subtota1') and broken spacing.",
        "expected": {
            "invoice_number": "STA-9921/X",
            "invoice_date": "2026-10-28",
            "due_date": "2026-11-11",
            "vendor_name": "CV Sinar Teknik Abadi",
            "total_amount": 1850000.0,
            "currency": "IDR",
        },
    },
    {
        "file": "inv_07_messy_scanned_photo.png",
        "category": "messy_scan",
        "notes": "Skewed, noisy, slightly blurred scanned invoice with translucent red PAID stamp.",
        "expected": {
            "invoice_number": "SOS-77412",
            "invoice_date": "2026-11-15",
            "due_date": "2026-12-15",
            "vendor_name": "Summit Office Supplies LLC",
            "total_amount": 653.4,
            "currency": "USD",
        },
    },
    {
        "file": "inv_08_messy_smudged_hard.png",
        "category": "messy_incomplete_hard",
        "notes": "Hard scan with prominent PO# distractor, no due date, and ink blotch obscuring both tax and total_amount -> null.",
        "expected": {
            "invoice_number": "HBR-308B",
            "invoice_date": "2026-11-29",
            "due_date": None,
            "vendor_name": "Harborline Freight Co.",
            "total_amount": None,
            "currency": "USD",
        },
    },
    {
        "file": "inv_09_ambiguous_date_multitotal.pdf",
        "category": "ambiguous_complex",
        "notes": "Cross-border USD invoice with ambiguous numeric date '04/07/2026' (no locale clue -> null), vague 'Net 14' terms (due_date -> null), and Invoice Total ($4,620) vs Balance Due ($3,000) after deposit & credit deductions.",
        "expected": {
            "invoice_number": "MCA-2026-884",
            "invoice_date": None,
            "due_date": None,
            "vendor_name": "Meridian Crest Advisory",
            "total_amount": 3000.0,
            "currency": "USD",
        },
    },
    {
        "file": "inv_10_messy_fax_lowres.png",
        "category": "messy_degraded_revision",
        "notes": "Low-DPI compressed scan with heavy shadow, skew, blur, and manual red-ink strikethrough revising printed Rp 1.880.000 down to Rp 1.680.000.",
        "expected": {
            "invoice_number": "BMJ-860B/XI",
            "invoice_date": "2026-11-08",
            "due_date": "2026-11-22",
            "vendor_name": "CV Berkah Makmur Jaya",
            "total_amount": 1680000.0,
            "currency": "IDR",
        },
    },
]


def main() -> None:
    INVOICES_DIR.mkdir(parents=True, exist_ok=True)
    DATA_DIR.mkdir(parents=True, exist_ok=True)

    builders = {
        "inv_01_clean_corporate.pdf": build_inv_01_pdf,
        "inv_02_indonesian_idr.pdf": build_inv_02_pdf,
        "inv_03_european_eur.png": build_inv_03_png,
        "inv_04_incomplete_missing_fields.pdf": build_inv_04_pdf,
        "inv_05_text_email_receipt.txt": build_inv_05_txt,
        "inv_06_messy_ocr_text.txt": build_inv_06_txt,
        "inv_07_messy_scanned_photo.png": build_inv_07_png,
        "inv_08_messy_smudged_hard.png": build_inv_08_png,
        "inv_09_ambiguous_date_multitotal.pdf": build_inv_09_pdf,
        "inv_10_messy_fax_lowres.png": build_inv_10_png,
    }

    for filename, builder in builders.items():
        target = INVOICES_DIR / filename
        builder(target)
        print(f"Generated {target.relative_to(ROOT)} ({target.stat().st_size:,} bytes)")

    # Validate every ground-truth entry against InvoiceExtraction schema
    validated_records = []
    for rec in EXPECTED_RECORDS:
        model = InvoiceExtraction.model_validate(rec["expected"])
        validated_records.append(
            {
                "file": rec["file"],
                "category": rec["category"],
                "notes": rec["notes"],
                "expected": model.model_dump(),
            }
        )

    expected_path = DATA_DIR / "expected.json"
    expected_path.write_text(
        json.dumps(validated_records, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    print(f"Saved validated ground truth to {expected_path.relative_to(ROOT)} ({len(validated_records)} invoices)")


if __name__ == "__main__":
    main()
