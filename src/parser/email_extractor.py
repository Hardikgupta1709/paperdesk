"""Find unique email addresses in manuscript text."""
import re


def find_emails(text: str) -> list[str]:
    found = re.findall(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}", text or "")
    seen = set()
    result = []
    for email in found:
        if email.lower() not in seen:
            seen.add(email.lower())
            result.append(email)
    return result
