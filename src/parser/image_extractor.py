"""Receipt parsing for PDF, JPEG and PNG; extraction is not payment verification."""
from __future__ import annotations
import re
from typing import Optional

from .documents import receipt_text
from .workflow import Pipeline, RECEIPT

NUMBER = r"\d+(?:,\d{2,3})*(?:\.\d{1,2})?(?![\d.,]\d|\w)"
CURRENCY = r"(INR|USD|EUR|GBP|Rs\.?|₹|\$|€|£)"


def _payment_amount(text: str):
    # Tesseract's English model often reads ₹ as ~ or %. Only accept such a
    # token in an Indian payment's payee block, never on the account/UTR line.
    if re.search(r"\b(?:PhonePe|UPI)\b", text, re.I) and re.search(r"\bUTR\b", text, re.I):
        payee = re.search(r"\bPaid to\b([^\n]*(?:\n[^\n]*){0,3})", text, re.I)
        if payee:
            block = re.split(r"Payment Details|Debited from|Transaction ID|UTR\b",payee[1],flags=re.I)[0]
            match = re.search(r"(?<!\S)[~%₹][ \t]*(" + NUMBER + r")[ \t]*$", block, re.M)
            if match:
                return match[1].replace(",", ""), "INR"

    labelled = r"\b(?:total(?:\s*(?:amount|paid))?|amount(?:\s*paid)?|paid\s*amount|payment\s*amount)\s*[:=]?\s*"
    for pattern in (labelled + CURRENCY + r"?\s*(" + NUMBER + ")",
                    r"(?<!\w)" + CURRENCY + r"\s*(" + NUMBER + ")"):
        match = re.search(pattern, text, re.I)
        if match:
            raw = (match[1] or "").upper().rstrip(".")
            currency = {"₹":"INR","RS":"INR","$":"USD","€":"EUR","£":"GBP"}.get(raw, raw or None)
            return match[2].replace(",", ""), currency
    return None, None


def extract_transaction_id(text: str) -> Optional[str]:
    labelled = re.compile(
        r"\b(?:UPI\s*(?:transaction|reference)|transaction|txn|payment|bank\s*reference|reference|ref|order|receipt)"
        r"\s*(?:id|no\.?|number|#)?\s*[:#-]?\s*\n?\s*([A-Z0-9][A-Z0-9/-]{7,47})\b", re.I
    )
    # Prefer explicitly labelled transaction identifiers over unrelated references.
    for match in labelled.finditer(text):
        value = match.group(1).strip("/-")
        if any(c.isdigit() for c in value) and not re.fullmatch(r"\d{1,4}[-/]\d{1,2}[-/]\d{2,4}", value):
            return value.upper()
    utr = re.search(r"\b(?:UTR|RRN)\s*(?:no\.?|number|id)?\s*[:#-]?\s*([A-Z0-9]{8,35})\b", text, re.I)
    return utr.group(1).upper() if utr else None


def extract_payment_details(text: str) -> dict:
    result = dict(transaction_id=None, utr_number=None, amount=None, currency=None, date=None, time=None,
                  payment_method=None, status=None, upi_id=None, bank_name=None)
    if not text:
        return result
    result["transaction_id"] = extract_transaction_id(text)
    utr = re.search(r"\b(?:UTR|RRN)\s*(?:no\.?|number|id)?\s*[:#-]?\s*([A-Z0-9]{8,35})\b", text, re.I)
    if utr:
        result["utr_number"] = utr.group(1).upper()
    result["amount"], result["currency"] = _payment_amount(text)
    date = re.search(r"\b(?:\d{4}[-/]\d{1,2}[-/]\d{1,2}|\d{1,2}[-/]\d{1,2}[-/]\d{2,4}|\d{1,2}\s+[A-Za-z]{3,9},?\s+\d{4})\b", text)
    if date:
        result["date"] = date.group()
    clock = r"\b(?:[01]?\d|2[0-3]):[0-5]\d(?::[0-5]\d)?(?:[ \t]*[AP]M)?\b"
    # A phone status bar often precedes the actual transaction timestamp.
    time = re.search(clock, text[date.end():date.end()+32], re.I) if date else None
    time = time or re.search(clock, text, re.I)
    if time:
        result["time"] = time.group()
    upi = re.search(r"\b[\w.\-]+@[\w.\-]+\b", text)
    if upi:
        result["upi_id"] = upi.group()
    for method in ("CREDIT CARD", "DEBIT CARD", "NET BANKING", "BANK TRANSFER", "UPI", "PAYPAL", "WALLET", "PHONEPE", "GPAY", "PAYTM"):
        if re.search(r"\b"+re.escape(method)+r"\b", text, re.I):
            result["payment_method"] = method
            break
    # Negative statuses win over incidental words such as "amount paid".
    for label, pattern in (("FAILED", r"\b(?:failed|declined|unsuccessful|rejected)\b"),
                           ("PENDING", r"\b(?:pending|processing)\b"),
                           ("SUCCESS", r"\b(?:success(?:ful(?:ly)?)?|completed|paid)\b")):
        if re.search(pattern, text, re.I):
            result["status"] = label
            break
    account = re.split(r"\bPowered by\b", text, flags=re.I)[0]
    for bank in ("SBI", "HDFC", "ICICI", "AXIS", "KOTAK", "PNB", "YES BANK"):
        if re.search(r"\b"+re.escape(bank)+r"\b", account, re.I):
            result["bank_name"] = bank
            break
    return result


def extract_receipt(data: bytes) -> dict:
    pipeline=Pipeline(RECEIPT)
    try:
        text, source = receipt_text(data,pipeline)
        pipeline.move("extract_fields")
        details = extract_payment_details(text)
    except Exception:
        pipeline.fail()
        raise
    warnings = []
    if not details["transaction_id"] or not details["amount"]:
        warnings.append("Some payment fields could not be detected.")
    if details["status"] in ("FAILED", "PENDING"):
        warnings.append("The receipt appears to show an unsuccessful or pending transaction.")
    pipeline.move("partial" if not details["transaction_id"] or not details["amount"] else "complete")
    return {**details, "source": source, "warnings": warnings, "pipeline":pipeline.history}


def extract_payment_info_from_image(image_file, grobid_server=None, use_tesseract=True, use_easyocr=False):
    """Compatibility entry point used by the original Streamlit interface."""
    if hasattr(image_file, "seek"):
        image_file.seek(0)
    data = image_file.read() if hasattr(image_file, "read") else bytes(image_file)
    return extract_receipt(data)


def format_payment_details(details):
    return "\n".join(f"{key.replace('_', ' ').title()}: {value}" for key, value in details.items() if value and key != "warnings")
