"""Generate synthetic public fixtures for the Paperdesk document workbench."""
import io
from pathlib import Path

import pymupdf as fitz
from PIL import Image

OUTPUT = Path(__file__).resolve().parent.parent / "frontend" / "samples"
OUTPUT.mkdir(parents=True, exist_ok=True)


def scan(page, dest):
    pix = page.get_pixmap(matrix=fitz.Matrix(2, 2), alpha=False)
    with fitz.open() as document:
        new_page = document.new_page(width=page.rect.width, height=page.rect.height)
        new_page.insert_image(new_page.rect, stream=pix.tobytes("png"))
        document.save(OUTPUT / dest, garbage=4, deflate=True)


with fitz.open() as paper:
    page = paper.new_page(width=595, height=842)
    paper.set_metadata({"title": "Robust Document Extraction for Research Portals", "author": "Alice M. Turner; Daniel K. Lee"})
    page.insert_text((42, 65), "ROBUST DOCUMENT EXTRACTION", fontsize=22, fontname="hebo")
    page.insert_text((42, 94), "FOR RESEARCH PORTALS", fontsize=22, fontname="hebo")
    for y, text, size in [
        (129, "Alice M. Turner", 16),
        (152, "Daniel K. Lee", 16),
        (176, "Example University", 13),
        (197, "alice@example.org", 13),
        (232, "Abstract: This synthetic paper evaluates document extraction", 12),
        (250, "with OCR and structured metadata parsing for research portals.", 12),
        (283, "Keywords: document extraction, OCR, metadata", 12),
        (326, "1. Introduction", 14),
        (350, "This document is an example for parser testing only.", 12),
        (786, "SYNTHETIC SAMPLE - NOT A REAL RESEARCH SUBMISSION", 11),
    ]:
        page.insert_text((42, y), text, fontsize=size)
    paper.save(OUTPUT / "sample-paper.pdf", deflate=True)
    scan(page, "sample-scanned-paper.pdf")

with fitz.open() as receipt:
    page = receipt.new_page(width=620, height=500)
    page.insert_text((42, 48), "SYNTHETIC SAMPLE - NOT A PAYMENT RECORD", fontsize=14, fontname="hebo", color=(0.6, 0.1, 0.1))
    page.insert_text((42, 93), "PAYMENT SUCCESSFUL", fontsize=25, fontname="hebo")
    for y, text in [
        (144, "Transaction ID: TEST12345678901"),
        (182, "UTR: 123456789012"),
        (220, "Amount paid: INR 1,250.50"),
        (258, "Payment method: UPI"),
        (296, "Payment date: 2026-01-15"),
        (334, "Time: 10:30 AM"),
        (372, "UPI ID: demo@example.invalid"),
        (442, "Example data for OCR testing. No payment was made."),
    ]:
        page.insert_text((42, y), text, fontsize=18 if y < 400 else 12)
    receipt.save(OUTPUT / "sample-receipt.pdf", deflate=True)
    pix = page.get_pixmap(matrix=fitz.Matrix(2, 2), alpha=False)
    png = pix.tobytes("png")
    (OUTPUT / "sample-receipt.png").write_bytes(png)
    with Image.open(io.BytesIO(png)) as image:
        image.save(OUTPUT / "sample-receipt.jpg", quality=93)
    scan(page, "sample-scanned-receipt.pdf")
