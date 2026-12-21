"""Bounded document validation and local extraction. No external calls by default."""
from __future__ import annotations

import io
import os
import re
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

try:
    import pymupdf as fitz
except ImportError:
    import fitz
from PIL import Image, ImageOps, UnidentifiedImageError

MAX_PDF_BYTES = 12 * 1024 * 1024
MAX_RECEIPT_BYTES = 8 * 1024 * 1024
MAX_PDF_PAGES = 100
MAX_RECEIPT_PAGES = 5
MAX_PIXELS = 20_000_000

class DocumentError(ValueError):
    pass


def open_pdf(data: bytes, *, receipt: bool = False):
    limit = MAX_RECEIPT_BYTES if receipt else MAX_PDF_BYTES
    if not data or len(data) > limit or not data.startswith(b"%PDF-"):
        raise DocumentError("Upload a valid PDF within the file size limit.")
    try:
        doc = fitz.open(stream=data, filetype="pdf")
        if doc.needs_pass or not 1 <= len(doc) <= (MAX_RECEIPT_PAGES if receipt else MAX_PDF_PAGES):
            doc.close()
            raise DocumentError("Password-protected, empty or overlong PDFs are not supported.")
        return doc
    except DocumentError:
        raise
    except Exception as exc:
        raise DocumentError("This PDF could not be read.") from exc


def load_image(data: bytes):
    if not data or len(data) > MAX_RECEIPT_BYTES:
        raise DocumentError("Receipt must be an image or PDF under 8 MB.")
    try:
        with Image.open(io.BytesIO(data)) as source:
            if source.format not in {"PNG", "JPEG"} or source.width * source.height > MAX_PIXELS:
                raise DocumentError("Only PNG/JPEG images up to 20 megapixels are supported.")
            fmt = source.format
            image = ImageOps.exif_transpose(source).convert("RGB")
        return image, "image/png" if fmt == "PNG" else "image/jpeg"
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise DocumentError("This receipt image could not be read.") from exc


def validate_receipt(data: bytes) -> str:
    if data.startswith(b"%PDF-"):
        with open_pdf(data, receipt=True):
            return "application/pdf"
    _, mime = load_image(data)
    return mime


def ocr_available() -> bool:
    return bool(shutil.which(os.getenv("TESSERACT_CMD", "tesseract")))


def ocr_image(image: Image.Image) -> str:
    # Scale small receipts; bound larger inputs before OCR.
    image = ImageOps.autocontrast(ImageOps.grayscale(image))
    image.thumbnail((3000, 3000))
    scale = min(2, 1200 / image.width, 3000 / image.height)
    if scale > 1:
        image = image.resize((int(image.width * scale), int(image.height * scale)))
    return _tesseract(image)


def _tesseract(image: Image.Image, *, boxes=False) -> str:
    if not ocr_available():
        raise DocumentError("OCR is unavailable on this server. Enter details manually.")
    with TemporaryDirectory() as temp:
        path = Path(temp) / "image.png"
        image.save(path)
        try:
            completed = subprocess.run(
                [os.getenv("TESSERACT_CMD", "tesseract"), str(path), "stdout", "-l", os.getenv("OCR_LANGUAGE", "eng"), "--psm", "6",
                 *(["tsv"] if boxes else [])],
                capture_output=True, text=True, timeout=25, check=True,
            )
        except (subprocess.TimeoutExpired, subprocess.CalledProcessError, OSError) as exc:
            raise DocumentError("OCR could not read this document. Enter details manually.") from exc
    return completed.stdout.strip()


def _sbi_badge(image, box):
    """Match the blue keyhole on a white disk, only beside a masked debit account."""
    x, y, w, h = box
    if min(w, h) < 32 or not 0.9 <= w/h <= 1.1:
        return False
    badge = image.crop((x, y, x+w, y+h)).resize((32, 32))
    # Check the blue ring, white border, centre and vertical opening separately.
    for px, py in ((8,16),(23,16),(16,8),(10,10),(21,10),(11,22),(20,22)):
        r, g, b = badge.getpixel((px,py))
        if b < 130 or b-r < 80 or b-g < 40:
            return False
    for px, py in ((2,16),(29,16),(16,2),(16,29),(16,16),(16,19),(16,23)):
        if max(min(badge.getpixel((i,py))) for i in (px-1,px,px+1)) < 155:
            return False
    return True


def _receipt_ocr(image: Image.Image) -> str:
    # Light type on coloured headers can disappear during automatic binarization.
    # Preserve the original resolution of phone screenshots for thin glyphs.
    image.thumbnail((3000, 3000))
    gray = ImageOps.grayscale(image)
    if sum(gray.histogram()[:90]) < gray.width * gray.height * 0.5:
        return ocr_image(image)
    ink = gray.point(lambda v: 0 if v > 128 else 255)
    rows = {}
    for line in _tesseract(ink, boxes=True).splitlines():
        fields = line.split("\t", 11)
        if len(fields) == 12 and fields[0] == "5" and fields[-1].strip():
            key = tuple(fields[1:5])
            rows.setdefault(key, []).append((fields[-1], tuple(map(int,fields[6:10]))))
    lines = [" ".join(word for word, _ in row) for row in rows.values()]
    text = "\n".join(lines)
    if not re.search(r"\b(?:UTR|transaction|amount|paid|payment|UPI|total)\b", text, re.I):
        return ocr_image(image)
    for index, row in enumerate(rows.values()):
        if (index and len(row) >= 2 and "debited from" in lines[index-1].lower()
                and re.fullmatch(r"[xX*•]{3,}\d{3,6}", row[1][0]) and _sbi_badge(image, row[0][1])):
            lines[index] = "SBI " + lines[index]
    return "\n".join(lines)


def render_page(page) -> Image.Image:
    rect = page.rect
    scale = min(2.5, 2800 / max(rect.width, rect.height, 1))
    pixmap = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False, colorspace=fitz.csRGB)
    return Image.frombytes("RGB", (pixmap.width, pixmap.height), pixmap.samples)


def receipt_text(data: bytes, pipeline=None) -> tuple[str, str]:
    if data.startswith(b"%PDF-"):
        with open_pdf(data, receipt=True) as doc:
            if pipeline: pipeline.move("pdf_text")
            parts = [page.get_text() for page in doc]
            method = "PDF text"
            # OCR scanned pages (at most two per request).
            scanned=[i for i, value in enumerate(parts) if len(value.strip()) < 30][:2]
            if scanned and pipeline: pipeline.move("ocr")
            for index in scanned:
                parts[index] = _receipt_ocr(render_page(doc[index]))
                method = "PDF text + OCR"
            return "\n".join(parts), method
    image, _ = load_image(data)
    if pipeline:
        pipeline.move("image_decode")
        pipeline.move("ocr")
    return _receipt_ocr(image), "Tesseract OCR"


def clean_lines(text: str) -> list[str]:
    return [re.sub(r"\s+", " ", line).strip() for line in text.splitlines() if line.strip()]
