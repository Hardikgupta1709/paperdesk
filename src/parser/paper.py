"""GROBID-backed metadata parsing with an offline PDF/OCR fallback."""
from __future__ import annotations

import os
import re
import unicodedata
import logging

from .documents import clean_lines, open_pdf, ocr_available, ocr_image, render_page, DocumentError
from .email_extractor import find_emails
from .workflow import Pipeline, PAPER
from .grobid_client import parse_pdf_with_grobid, extract_metadata_from_tei

logger = logging.getLogger(__name__)

BANNER = re.compile(r"working paper series|^proceedings of|^arxiv[: ]|^preprint$|^research article$|^conference paper$|^journal of|^copyright", re.I)
NON_AUTHOR = re.compile(r"\b(university|institute|college|department|laboratory|national|bureau|school|research|working|paper|abstract|keywords|introduction|conference|journal|street|avenue|copyright|performance|analysis|system|method|learning|trading|report|press|volume|issue|received|accepted|march|january|february|april|may|june|july|august|september|october|november|december)\b|@|https?://",re.I)


def header_title(lines):
    candidates = [(i,line) for i,line in enumerate(lines[:12]) if len(line)>=8 and not BANNER.search(line) and not re.match(r"^(?:\d|https?://)",line,re.I)]
    if not candidates:
        return "",-1
    index,title=candidates[0]
    end=index
    if title.isupper():
        for i in range(index+1,min(index+3,len(lines))):
            value=lines[i]
            if not value.isupper() or BANNER.search(value) or re.search(r"\b(?:university|institute|department|abstract|keywords)\b",value,re.I):
                break
            title += " "+value
            end=i
    return title[:350],end


def _header_key(value):
    # PDF libraries can insert different spaces between glyphs or ligatures.
    return re.sub(r"[^\w]", "", unicodedata.normalize("NFKC", value).casefold())


def _strip_author_markers(value):
    # Affiliation footnotes may be adjacent, separated by spaces or superscript.
    value = unicodedata.normalize("NFKC", value)
    return re.sub(r"(?<=[^\W\d_])\s*(?:[0-9]+(?:\s*[,–-]\s*[0-9]+)*(?:\s*[*†‡]+)?|[*†‡]+)(?=\s*(?:[,;]|\band\b|&|$))", "", value, flags=re.I)


def possible_authors(lines, end):
    if end<0:
        return []
    results=[]
    for line in lines[end+1:end+9]:
        if NON_AUTHOR.search(line) or re.match(r"^(?:\d|https?://)",line,re.I):
            break
        group=[]
        for part in re.split(r"[,;]|\s+and\s+|\s+&\s+",_strip_author_markers(line)):
            part=re.sub(r"[\d*†‡]+$","",part.strip()).strip()
            words=part.split()
            if not 2<=len(words)<=6 or len(part)>100:
                group=[];break
            if not all(re.fullmatch(r"[^\W\d_][^\W\d_.'’–-]*[.'’–-]?",word,re.UNICODE) and (word[0].isupper() or word.lower() in {"de","van","von","da","del"}) for word in words):
                group=[];break
            # All-uppercase name blocks and initials-only chunks are too ambiguous.
            if part.isupper() or not any(len(word)>2 for word in words):
                group=[];break
            group.append(part)
        if not group:
            break
        results.extend(group)
    return list(dict.fromkeys(results))


def local_metadata(data: bytes, pipeline=None) -> dict:
    with open_pdf(data) as doc:
        if pipeline: pipeline.move("local_pdf")
        metadata = doc.metadata or {}
        first = doc[0]
        parts = [doc[i].get_text() for i in range(min(5, len(doc)))]
        source = "Local PDF"
        warnings = []
        scanned = [i for i,part in enumerate(parts[:2]) if len(part.strip())<40]
        if scanned:
            if pipeline: pipeline.move("ocr")
            if ocr_available():
                for index in scanned:
                    try:
                        parts[index] = ocr_image(render_page(doc[index]))
                        source = "Local PDF + OCR"
                    except DocumentError:
                        warnings.append("A scanned page could not be read. Enter missing details manually.")
            else:
                warnings.append("This looks like a scanned PDF; OCR is not installed.")
        if pipeline: pipeline.move("metadata")
        first_text=parts[0]
        text="\n".join(parts)
        lines = clean_lines(first_text)
        fallback_title, title_end = header_title(lines)
        title = (metadata.get("title") or "").strip()
        if not title or title.lower() in {"untitled", "microsoft word", "document"}:
            # Use the largest meaningful font spans near the top of page one.
            spans = []
            for block in first.get_text("dict").get("blocks", []):
                for line in block.get("lines", []):
                    line_spans = line.get("spans", [])
                    value = " ".join(s.get("text", "").strip() for s in line_spans).strip()
                    if len(value) >= 8 and line_spans and line["bbox"][1] < first.rect.height * .45 and not BANNER.search(value) and not re.search(r"@|doi:|copyright|^abstract\b", value, re.I):
                        spans.append((max(s["size"] for s in line_spans), value))
            if spans:
                largest = max(size for size, _ in spans)
                title = " ".join(value for size, value in spans if size >= largest * .97)[:350]
            elif lines:
                title = fallback_title
        raw_author = (metadata.get("author") or "").strip()
        authors = [item.strip() for item in re.split(r";|\band\b", raw_author) if item.strip()]
        if not authors:
            # Locate the end of the actual title before trying plausible author lines.
            if title:
                normalized_title = _header_key(title)
                for index,line in enumerate(lines[:12]):
                    key = _header_key(line)
                    if len(key)>7 and key in normalized_title:
                        title_end=index
            authors=possible_authors(lines,title_end)
            if authors:
                warnings.append("Author names inferred from the document header; review carefully.")
        affiliations = []
        for index, line in enumerate(lines[:20]):
            if not re.search(r"\b(university|institute|college|department|laboratory|school of|bureau of)\b", line, re.I) or len(line)>=220:
                continue
            value = re.sub(r"^[\d*†‡]+\s*", "", line)
            # Wrapped postal/campus lines belong to the preceding affiliation.
            if index+1<len(lines):
                following=lines[index+1]
                if "," in following and len(following)<140 and not re.search(r"@|\b(?:author|abstract|keywords|university|department|institute)\b", following,re.I) and re.search(r"\d{4,}|,\s*[A-Z][a-z]+\s*[,.]?$", following):
                    value += " " + following
            affiliations.append(value)
        affiliations = list(dict.fromkeys(affiliations))
        abstract = re.search(r"\babstract\s*[:—–-]?\s*(.+?)(?=\n\s*(?:keywords|index terms|introduction|1\s*[.])\b|\Z)", text, re.I | re.S)
        keywords = re.search(r"\b(?:keywords|index terms)\s*[:—–-]?\s*([^\n]+)", text, re.I)
        result = {"title": re.sub(r"\s+", " ", title).strip() if title else "", "authors": authors, "emails": find_emails(text),
                  "affiliations": affiliations, "abstract": re.sub(r"\s+", " ", abstract.group(1)).strip()[:4000] if abstract else "",
                  "keywords": [s.strip() for s in re.split(r"[,;]", keywords.group(1)) if s.strip()] if keywords else [],
                  "publication_date": "", "source": source, "warnings": warnings}
        if not authors:
            warnings.append("Author names were not confidently detected. Enter them manually.")
        return result


PAPER_FIELDS = ("title", "authors", "emails", "affiliations", "abstract", "keywords")


def grobid_metadata(data: bytes, url: str) -> dict:
    tei = parse_pdf_with_grobid(data, url, max_retries=3)
    result = extract_metadata_from_tei(tei)
    # Only return header metadata. Never send the paper body to the browser.
    result["emails"] = find_emails(" ".join(result.get("emails") or []))
    return {key: result.get(key) for key in (*PAPER_FIELDS, "publication_date")}


def extract_paper(data: bytes, allow_grobid: bool = True) -> dict:
    pipeline = Pipeline(PAPER)
    url = os.getenv("GROBID_URL", "").strip().rstrip("/")
    primary = {}
    warning = ""
    if url and allow_grobid:
        # Validate file type, encryption and page limits before sending any bytes.
        with open_pdf(data):
            pass
        pipeline.move("grobid")
        try:
            primary = grobid_metadata(data, url)
        except Exception as exc:
            logger.warning("GROBID extraction failed (%s); using local parser", type(exc).__name__)
            warning = "GROBID is unavailable. Used local extraction."
        if all(primary.get(key) for key in PAPER_FIELDS):
            pipeline.move("complete")
            return {**primary, "publication_date": primary.get("publication_date") or "",
                    "source": "GROBID", "pipeline": pipeline.history, "warnings": []}
        pipeline.move("fallback")
        if not warning and not any(primary.values()):
            warning = "GROBID returned no metadata. Used local extraction."

    try:
        result = local_metadata(data, pipeline)
    except Exception:
        pipeline.fail()
        raise
    if any(primary.values()):
        result.update({key: value for key, value in primary.items() if value})
        result["source"] = "GROBID + " + result["source"]
        if primary.get("authors"):
            result["warnings"] = [w for w in result["warnings"] if not w.startswith("Author names")]
    if warning:
        result["warnings"].append(warning)
    partial = not all(result.get(key) for key in PAPER_FIELDS)
    pipeline.move("partial" if partial else "complete")
    result["pipeline"] = pipeline.history
    return result
