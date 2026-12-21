"""Extract searchable PDF text and unique email addresses."""
import re
from pathlib import Path
from .documents import open_pdf


def extract_full_text(pdf_path: str) -> str:
    with open_pdf(Path(pdf_path).read_bytes()) as document:
        return "\n".join(page.get_text() for page in document)


def find_emails(text: str) -> list[str]:
    found = re.findall(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}", text or "")
    seen = set()
    result = []
    for email in found:
        if email.lower() not in seen:
            seen.add(email.lower())
            result.append(email)
    return result
