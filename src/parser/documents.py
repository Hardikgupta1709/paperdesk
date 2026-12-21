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


def _tesseract(image: Image.Image, *, boxes=False, psm=6, timeout=25, language=None) -> str:
    if not ocr_available():
        raise DocumentError("OCR is unavailable on this server. Enter details manually.")
    with TemporaryDirectory() as temp:
        path = Path(temp) / "image.png"
        image.save(path)
        try:
            completed = subprocess.run(
                [os.getenv("TESSERACT_CMD", "tesseract"), str(path), "stdout", "-l", language or os.getenv("OCR_LANGUAGE", "eng"), "--psm", str(psm),
                 *(["tsv"] if boxes else [])],
                capture_output=True, text=True, timeout=timeout, check=True,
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


def _retry_amount(image, text, rows, amount_reader, dark):
    """Recover difficult currency glyphs without replacing other parsed fields."""
    if not amount_reader:
        return text
    amount, currency = amount_reader(text)
    if amount and currency:
        return text
    gray = ImageOps.grayscale(image)
    normalized = ImageOps.autocontrast(ImageOps.invert(gray) if dark else gray)
    candidates = []
    domestic = bool(re.search(r"\b(?:PhonePe|UPI)\b",text,re.I) and re.search(r"\bUTR\b",text,re.I))
    # Indian payment screenshots often put the amount in a separate right-hand
    # column beside the payee. Re-read that small region at higher resolution.
    if rows and domestic:
        lines = [" ".join(word for word, _ in row) for row in rows]
        for index, line in enumerate(lines[:-1]):
            if not re.search(r"\bPaid to\b",line,re.I):
                continue
            row = rows[index+1]
            if not row or re.search(r"Payment Details|Debited from|Transaction ID|UTR|@",lines[index+1],re.I):
                break
            top = min(box[1] for _,box in row)
            bottom = max(box[1]+box[3] for _,box in row)
            height = bottom-top
            if 0 < height < image.height*.10:
                # Only the far right of the payee line, not the debit/UTR row.
                right_words = [box for _, box in row if box[0] > image.width*.70]
                if right_words:
                    left = max(int(image.width*.70), min(box[0] for box in right_words)-height//2)
                    right = min(image.width,max(box[0]+box[2] for box in right_words)+height//2)
                else:
                    left,right = int(image.width*.75),image.width
                crop = normalized.crop((left,max(0,top-height//2),right,min(image.height,bottom+height//2)))
                natural = ImageOps.expand(crop,border=16,fill=255)
                scaled = ImageOps.expand(crop.resize((crop.width*2,crop.height*2),Image.Resampling.LANCZOS),border=16,fill=255)
                # Hindi OCR recognizes the rupee glyph directly; English models
                # often confuse it with punctuation, digits or foreign currencies.
                large = ImageOps.expand(crop.resize((crop.width*3,crop.height*3),Image.Resampling.LANCZOS),border=16,fill=255)
                contrast = scaled.point(lambda v:0 if v<165 else 255)
                candidates.extend([(natural,7,True,"hin"),(scaled,7,True,"hin"),
                                   (contrast,7,True,None),(large,7,True,None),
                                   (natural,7,True,None),(scaled,7,True,None)])
            break
    candidates.append((normalized, 11, False, None))
    for variant, psm, isolated, language in candidates:
        try:
            retry = _tesseract(variant,psm=psm,timeout=5,language=language)
        except DocumentError:
            continue
        if isolated:
            # Require a currency-like token, not a bare number, in the crop.
            retry = "PhonePe\nPaid to\n" + retry + "\nUTR: 000000000000"
        candidate_amount, candidate_currency = amount_reader(retry)
        if candidate_amount and candidate_currency and (not amount or amount == candidate_amount) and (not domestic or candidate_currency=="INR"):
            return "Amount: " + candidate_currency + " " + candidate_amount + "\n" + text
    return text


def _receipt_ocr(image: Image.Image, amount_reader=None) -> str:
    # Light type on coloured headers can disappear during automatic binarization.
    # Preserve the original resolution of phone screenshots for thin glyphs.
    image.thumbnail((3000, 3000))
    gray = ImageOps.grayscale(image)
    if sum(gray.histogram()[:90]) < gray.width * gray.height * 0.5:
        return _retry_amount(image, ocr_image(image), [], amount_reader, False)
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
        return _retry_amount(image, ocr_image(image), [], amount_reader, True)
    for index, row in enumerate(rows.values()):
        if (index and len(row) >= 2 and "debited from" in lines[index-1].lower()
                and re.fullmatch(r"[xX*•]{3,}\d{3,6}", row[1][0]) and _sbi_badge(image, row[0][1])):
            lines[index] = "SBI " + lines[index]
    return _retry_amount(image, "\n".join(lines), list(rows.values()), amount_reader, True)


def render_page(page) -> Image.Image:
    rect = page.rect
    scale = min(2.5, 2800 / max(rect.width, rect.height, 1))
    pixmap = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False, colorspace=fitz.csRGB)
    return Image.frombytes("RGB", (pixmap.width, pixmap.height), pixmap.samples)


def receipt_text(data: bytes, pipeline=None, amount_reader=None) -> tuple[str, str]:
    if data.startswith(b"%PDF-"):
        with open_pdf(data, receipt=True) as doc:
            if pipeline: pipeline.move("pdf_text")
            parts = [page.get_text() for page in doc]
            method = "PDF text"
            # OCR scanned pages (at most two per request).
            scanned=[i for i, value in enumerate(parts) if len(value.strip()) < 30][:2]
            if scanned and pipeline: pipeline.move("ocr")
            for index in scanned:
                parts[index] = _receipt_ocr(render_page(doc[index]), amount_reader)
                method = "PDF text + OCR"
            return "\n".join(parts), method
    image, _ = load_image(data)
    if pipeline:
        pipeline.move("image_decode")
        pipeline.move("ocr")
    return _receipt_ocr(image, amount_reader), "Tesseract OCR"


def clean_lines(text: str) -> list[str]:
    return [re.sub(r"\s+", " ", line).strip() for line in text.splitlines() if line.strip()]
