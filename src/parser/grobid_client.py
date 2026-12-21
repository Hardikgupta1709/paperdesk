"""Bounded GROBID REST client and TEI header metadata parser."""
from __future__ import annotations
import time
from xml.etree import ElementTree as ET
import requests
from .workflow import Pipeline, RETRY

MAX_TEI_BYTES=10*1024*1024
NS={"tei":"http://www.tei-c.org/ns/1.0"}

def parse_pdf_with_grobid(pdf_path: str,grobid_server: str,max_retries: int=3)->str:
    url=grobid_server.rstrip("/")+"/api/processFulltextDocument"
    last=None
    attempts=max(1,min(max_retries,3))
    machine=Pipeline(RETRY,"idle")
    for attempt in range(attempts):
        machine.move("requesting")
        try:
            with open(pdf_path,"rb") as file:
                with requests.post(url,files={"input":("paper.pdf",file,"application/pdf")},
                                   timeout=(5,25),stream=True,allow_redirects=False) as response:
                    response.raise_for_status()
                    if response.status_code!=200:
                        raise ValueError("GROBID did not return a document")
                    chunks=[];size=0
                    for chunk in response.iter_content(65536):
                        size+=len(chunk)
                        if size>MAX_TEI_BYTES:
                            raise ValueError("GROBID response exceeded allowed size")
                        chunks.append(chunk)
                    value=b"".join(chunks).decode("utf-8")
                    machine.move("succeeded")
                    return value
        except (requests.Timeout,requests.ConnectionError) as exc:
            last=exc
        except requests.HTTPError as exc:
            if exc.response is None or exc.response.status_code not in (429,502,503,504):
                machine.fail()
                raise
            last=exc
        except Exception:
            machine.fail()
            raise
        if attempt+1<attempts:
            machine.move("retry_wait")
            time.sleep(min(2**attempt,4))
        else:
            machine.fail()
    raise RuntimeError("GROBID could not process the paper") from last

def extract_text_from_element(element):
    return " ".join("".join(element.itertext()).split()) if element is not None else ""

def unique(values):
    return list(dict.fromkeys(value for value in values if value))

def extract_title_from_tei(root,ns=NS):
    # Only header titles, never titles from cited references.
    header=root.find(".//tei:teiHeader",ns)
    if header is None:
        header=root
    for path in (".//tei:titleStmt/tei:title[@type='main']", ".//tei:titleStmt/tei:title",
                 ".//tei:sourceDesc//tei:analytic/tei:title[@type='main']", ".//tei:sourceDesc//tei:analytic/tei:title"):
        title=extract_text_from_element(header.find(path,ns))
        if title:
            return title
    return None

def extract_metadata_from_tei(tei_xml: str,debug: bool=False)->dict:
    result={"title":None,"authors":[],"abstract":None,"keywords":[],"publication_date":None,
            "body_text":None,"emails":[],"affiliations":[]}
    if not tei_xml or len(tei_xml)>MAX_TEI_BYTES or "<!DOCTYPE" in tei_xml.upper():
        return result
    try:
        root=ET.fromstring(tei_xml)
    except ET.ParseError:
        return result
    if root.tag=="TEI":
        # Some deployments emit TEI without a namespace.
        for element in root.iter():
            if "}" not in element.tag:
                element.tag="{"+NS["tei"]+"}"+element.tag
    header=root.find(".//tei:teiHeader",NS)
    if header is None:
        return result
    result["title"]=extract_title_from_tei(root)
    authors=header.findall(".//tei:sourceDesc//tei:analytic/tei:author",NS) or header.findall(".//tei:sourceDesc//tei:author",NS) or header.findall(".//tei:titleStmt/tei:author",NS)
    names=[]
    for author in authors:
        person=author.find(".//tei:persName",NS)
        if person is None:
            person=author
        parts=[extract_text_from_element(el) for el in person.findall(".//tei:forename",NS)]
        parts.extend(extract_text_from_element(el) for el in person.findall(".//tei:surname",NS))
        name=" ".join(part for part in parts if part) or extract_text_from_element(author.find(".//tei:orgName",NS))
        if name:
            names.append(name)
    result["authors"]=unique(names)
    affiliations=[]
    for affil in header.findall(".//tei:affiliation",NS):
        orgs=unique(extract_text_from_element(el) for el in affil.findall(".//tei:orgName",NS))
        affiliations.append(", ".join(orgs) or extract_text_from_element(affil))
    result["affiliations"]=unique(affiliations)
    result["emails"]=unique(extract_text_from_element(el) for el in header.findall(".//tei:email",NS))
    result["abstract"]=extract_text_from_element(header.find(".//tei:abstract",NS)) or None
    result["keywords"]=unique(extract_text_from_element(el) for el in header.findall(".//tei:keywords/tei:term",NS))
    date=header.find(".//tei:publicationStmt/tei:date",NS)
    if date is not None:
        result["publication_date"]=date.get("when") or extract_text_from_element(date)
    body=root.find(".//tei:text/tei:body",NS)
    if body is not None:
        result["body_text"]=extract_text_from_element(body)[:2000]
    return result
