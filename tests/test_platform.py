"""End-to-end API and real parser smoke tests using isolated synthetic files."""
import asyncio
import io
import json
import os
import tempfile
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

try:
    import pymupdf as fitz
except ImportError:
    import fitz
import httpx
from PIL import Image, ImageDraw, ImageFont

from server import create_app
from src.parser.documents import DocumentError, ocr_available, _sbi_badge, _retry_amount
from src.parser.email_extractor import find_emails
from src.parser.grobid_client import extract_metadata_from_tei
from src.parser.image_extractor import extract_payment_details, extract_receipt, _payment_amount
from src.parser.paper import extract_paper, header_title, possible_authors

PASSWORD="test-organizer-secret"
PAPER_TEXT="An Efficient System for Test Research"
def pdf_bytes(receipt=False):
    with fitz.open() as doc:
        page=doc.new_page()
        if receipt:
            page.insert_text((50,70),"PAYMENT SUCCESSFUL",fontsize=18)
            page.insert_text((50,110),"Transaction ID: 123456789012",fontsize=14)
            page.insert_text((50,140),"Amount paid: INR 9000.00",fontsize=14)
            page.insert_text((50,170),"Payment method: UPI",fontsize=14)
        else:
            doc.set_metadata({"title":PAPER_TEXT,"author":"Jane Researcher; John Author"})
            page.insert_text((50,70),PAPER_TEXT,fontsize=20)
            page.insert_text((50,110),"Jane Researcher, John Author",fontsize=14)
            page.insert_text((50,145),"Example University",fontsize=12)
            page.insert_text((50,170),"jane@example.org",fontsize=12)
            page.insert_text((50,205),"Abstract: A synthetic document for parser tests.",fontsize=12)
            page.insert_text((50,230),"Keywords: testing, research",fontsize=12)
        return doc.tobytes()

def image_bytes():
    image=Image.new("RGB",(1200,650),"white")
    draw=ImageDraw.Draw(image)
    paths=["/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf","/System/Library/Fonts/Supplemental/Arial.ttf","/Library/Fonts/Arial.ttf"]
    font=next((p for p in paths if Path(p).exists()),None)
    if font is None:
        raise unittest.SkipTest("No suitable TrueType font available")
    for i,line in enumerate(["PAYMENT SUCCESSFUL","Transaction ID: 123456789012","Amount paid: INR 9000.00","Payment method: UPI"]):
        draw.text((60,65+i*110),line,font=ImageFont.truetype(font,42),fill="black")
    output=io.BytesIO()
    image.save(output,format="PNG")
    return output.getvalue()

class ParserTests(unittest.TestCase):
    @patch.dict(os.environ,{"GROBID_URL":""})
    def test_metadata(self):
        extracted=extract_paper(pdf_bytes())
        self.assertEqual(extracted["title"],PAPER_TEXT)
        self.assertEqual(extracted["authors"],["Jane Researcher","John Author"])
        self.assertEqual(extracted["emails"],["jane@example.org"])
        self.assertIn("Example University",extracted["affiliations"])
        self.assertIn("testing",extracted["keywords"])
        self.assertIn("synthetic",extracted["abstract"])

    def test_header_inference(self):
        lines=["WORKING PAPER SERIES","A PRACTICAL APPROACH TO","SCIENTIFIC DOCUMENT EXTRACTION","Jane A. Researcher","John Q. Author","Example University","January 2025"]
        title,end=header_title(lines)
        self.assertEqual(title,"A PRACTICAL APPROACH TO SCIENTIFIC DOCUMENT EXTRACTION")
        self.assertEqual(possible_authors(lines,end),["Jane A. Researcher","John Q. Author"])

    @patch.dict(os.environ, {"GROBID_URL": ""})
    def test_multiline_paper_with_affiliation_markers(self):
        with fitz.open() as doc:
            page=doc.new_page()
            for y, value, size in [
                (70,"A study of document",20),
                (95,"extraction from academic papers",20),
                (125,"Jane Doe 1 and John Smith 2 *",12),
                (150,"1*Department of Engineering, Example University",11),
                (165,"Jaipur, Rajasthan, 303007, India.",11),
                (185,"jane@example.org",11),
                (205,"Abstract: A synthetic research abstract.",11),
                (225,"Keywords: extraction, documents",11),
            ]:
                page.insert_text((50,y),value,fontsize=size)
            result=extract_paper(doc.tobytes())
        self.assertEqual(result["authors"],["Jane Doe","John Smith"])
        self.assertEqual(result["title"],"A study of document extraction from academic papers")
        self.assertEqual(result["affiliations"],["Department of Engineering, Example University Jaipur, Rajasthan, 303007, India."])
        self.assertEqual(result["pipeline"][-1],"complete")

    def test_receipt_retry_reads_payee_not_debit_account(self):
        image=Image.new("RGB",(1000,1600),"black")
        text="PhonePe\nPaid to\nExample Shop 250\nDebited from\nXXXX1234 250\nUTR: 123456789012"
        rows=[[("Paid",(100,100,40,20)),("to",(150,100,20,20))],
              [("Example",(100,140,100,25)),("Shop",(210,140,50,25)),("250",(800,140,60,25))]]
        with patch("src.parser.documents._tesseract",return_value="~50") as read:
            recovered=_retry_amount(image,text,rows,_payment_amount,True)
        self.assertEqual(_payment_amount(recovered),("50","INR"))
        self.assertEqual(read.call_args.kwargs["psm"],7)
        with patch("src.parser.documents._tesseract",return_value="250"):
            self.assertEqual(_retry_amount(image,text,rows,_payment_amount,True),text)
        with patch("src.parser.documents._tesseract",return_value="£90"):
            self.assertEqual(_retry_amount(image,text,rows,_payment_amount,True),text)

    @unittest.skipUnless(ocr_available(),"Tesseract not installed")
    def test_dark_phone_receipt_rupee_glyph(self):
        languages=subprocess.check_output([os.getenv("TESSERACT_CMD","tesseract"),"--list-langs"],text=True)
        if "hin" not in languages.splitlines():
            self.skipTest("Hindi OCR language not installed")
        paths=["/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
               "/System/Library/Fonts/Supplemental/Devanagari Sangam MN.ttc"]
        font_path=next((p for p in paths if Path(p).exists()),None)
        if not font_path:
            self.skipTest("No rupee-capable font")
        image=Image.new("RGB",(1179,2556),(24,20,31))
        draw=ImageDraw.Draw(image)
        latin=ImageFont.truetype(font_path,38)
        amount=ImageFont.truetype(font_path,48)
        for x,y,value in [
            (70,130,"Transaction Successful"),(70,205,"16 December 2026 at 7:33 PM"),
            (70,390,"Paid to"),(240,475,"EXAMPLE STORE"),(240,540,"synthetic@upi"),
            (70,705,"Payment Details"),(70,815,"PhonePe Transaction ID"),
            (70,880,"T12345678901234567"),(70,974,"Debited from"),
            (210,1057,"SBI XXXXXX1234"),(70,1135,"UTR: 123456789012")]:
            draw.text((x,y),value,font=latin,fill="white")
        draw.text((1010,470),"₹50",font=amount,fill="white")
        draw.text((1010,1050),"₹50",font=amount,fill="white")
        output=io.BytesIO()
        image.save(output,format="JPEG",quality=85)
        result=extract_receipt(output.getvalue())
        self.assertEqual((result["amount"],result["currency"]),("50","INR"))

    def test_tei(self):
        xml='<TEI xmlns="http://www.tei-c.org/ns/1.0"><teiHeader><fileDesc><titleStmt><title>Test</title></titleStmt><sourceDesc><biblStruct><analytic><author><persName><forename>Jane</forename><surname>Doe</surname></persName><affiliation><orgName>University</orgName></affiliation></author></analytic></biblStruct></sourceDesc></fileDesc></teiHeader></TEI>'
        result=extract_metadata_from_tei(xml)
        self.assertEqual(result["title"],"Test")
        self.assertEqual(result["authors"],["Jane Doe"])
        self.assertEqual(result["affiliations"],["University"])

    @patch.dict(os.environ, {"GROBID_URL": "http://localhost:8070"})
    @patch("src.parser.grobid_client.requests.post")
    def test_grobid_upload_and_header_only(self, post):
        paper = pdf_bytes()
        response = post.return_value.__enter__.return_value
        response.status_code = 200
        response.iter_content.return_value = [
            b"<TEI><teiHeader><titleStmt><title>Header title</title></titleStmt></teiHeader>",
            b"<text><body>Full manuscript text</body></text></TEI>",
        ]
        result = extract_paper(paper)
        self.assertTrue(post.call_args.args[0].endswith("/api/processHeaderDocument"))
        self.assertEqual(post.call_args.kwargs["files"]["input"], ("paper.pdf", paper, "application/pdf"))
        self.assertEqual(result["title"], "Header title")
        self.assertNotIn("body_text", result)

    @patch("src.parser.grobid_client.time.sleep")
    @patch("src.parser.grobid_client.requests.post")
    def test_grobid_cold_start_retry(self, post, sleep):
        import requests
        from src.parser.grobid_client import parse_pdf_with_grobid
        response=post.return_value.__enter__.return_value
        response.status_code=200
        response.iter_content.return_value=[b"<TEI/>"]
        post.side_effect=[requests.ConnectionError("warming up"),post.return_value]
        self.assertEqual(parse_pdf_with_grobid(pdf_bytes(),"http://grobid",max_retries=3),"<TEI/>")
        self.assertEqual(post.call_count,2)
        sleep.assert_called_once_with(3)

    def test_grobid_optional_and_fallback(self):
        with patch.dict(os.environ,{"GROBID_URL":"http://localhost:8070"}):
            with patch("src.parser.paper.parse_pdf_with_grobid") as grobid:
                extract_paper(pdf_bytes(),False)
                grobid.assert_not_called()
                grobid.side_effect=RuntimeError("offline")
                result=extract_paper(pdf_bytes(),True)
                self.assertEqual(result["title"],PAPER_TEXT)
                self.assertIn("unavailable", " ".join(result["warnings"]))
                grobid.assert_called_once()

    @patch.dict(os.environ,{"GROBID_URL":"http://localhost:8070"})
    def test_grobid_first_and_partial_fallback(self):
        data=pdf_bytes()
        header={"title":"Primary title","authors":["Primary Author"],"emails":["alice@example.org"],
                "affiliations":["Example University"],"abstract":"Example abstract","keywords":["keyword"]}
        with patch("src.parser.paper.grobid_metadata",return_value=header), patch("src.parser.paper.local_metadata") as local:
            result=extract_paper(data)
            self.assertEqual(result["pipeline"],["validating","grobid","complete"])
            self.assertEqual(result["source"],"GROBID")
            local.assert_not_called()
        with patch("src.parser.paper.grobid_metadata",return_value={"title":"Primary title"}) as grobid:
            result=extract_paper(data)
            self.assertEqual(result["title"],"Primary title")
            self.assertEqual(result["authors"],["Jane Researcher","John Author"])
            self.assertEqual(result["pipeline"][:4],["validating","grobid","fallback","local_pdf"])
            with self.assertRaises(DocumentError):
                extract_paper(b"invalid file")
            grobid.assert_called_once()

    def test_emails(self):
        self.assertEqual(find_emails("A@EXAMPLE.com a@example.com b@example.org"),["A@EXAMPLE.com","b@example.org"])

    def test_payment_patterns(self):
        r=extract_payment_details("Transaction ID: 123456789012\nAmount paid: INR 9,000.00\nUPI\nPayment failed")
        self.assertEqual(r["transaction_id"],"123456789012")
        self.assertEqual(r["amount"],"9000.00")
        self.assertEqual(r["currency"],"INR")
        self.assertEqual(r["status"],"FAILED")
        r=extract_payment_details("UTR: 123456789012\nTotal: USD 200.50")
        self.assertEqual(r["transaction_id"],"123456789012")
        self.assertEqual(r["currency"],"USD")
        self.assertEqual(r["amount"],"200.50")

    def test_phone_receipt_fields(self):
        text = ("9:51\nTransaction Successful\n2 January 2026 at 8:17 PM\nPaid to\n"
                "Shop {symbol}1,250.50\nshop@pty\nPhonePe Transaction ID\nT123456789012\n"
                "Debited from\nXXXXXX1111 21250\nUTR: 123456789012\nPowered by YES BANK")
        for symbol in ("~","%","=","₹","र","रं","रु"):
            r = extract_payment_details(text.format(symbol=symbol))
            self.assertEqual((r["amount"], r["currency"]), ("1250.50", "INR"))
            self.assertEqual((r["date"], r["time"]), ("2 January 2026", "8:17 PM"))
            self.assertIsNone(r["bank_name"])
        self.assertIsNone(extract_payment_details("Estimated ~800\nDiscount %20\nBalance =50")["amount"])
        self.assertIsNone(extract_payment_details("PhonePe\nPaid to\nStore 1234\nUTR: 123456789012")["amount"])
        self.assertEqual(extract_payment_details("Total £500")["currency"], "GBP")

    def test_bank_badge_requires_keyhole(self):
        image = Image.new("RGB",(96,96),"white")
        draw = ImageDraw.Draw(image)
        draw.ellipse((16,16,79,79), fill=(45,90,210))
        self.assertFalse(_sbi_badge(image,(0,0,96,96)))
        draw.ellipse((42,42,53,53),fill="white")
        draw.rectangle((46,48,49,81),fill="white")
        self.assertTrue(_sbi_badge(image,(0,0,96,96)))

    def test_partial_payment_warning(self):
        with fitz.open() as doc:
            page = doc.new_page()
            page.insert_text((50,70),"Payment receipt - Transaction ID: 123456789012")
            result = extract_receipt(doc.tobytes())
        self.assertEqual(result["warnings"], ["Some payment fields could not be detected."])
        self.assertEqual(result["pipeline"][-1], "partial")

    @unittest.skipUnless(ocr_available(),"Tesseract not installed")
    def test_dark_receipt_ocr(self):
        from PIL import ImageOps
        with Image.open(io.BytesIO(image_bytes())) as source:
            dark = ImageOps.invert(source.convert("RGB"))
        output = io.BytesIO()
        dark.save(output, format="JPEG")
        result = extract_receipt(output.getvalue())
        self.assertEqual(result["transaction_id"], "123456789012")
        self.assertEqual(result["amount"], "9000.00")
        self.assertEqual(result["warnings"], [])

    def test_pdf_receipt(self):
        r=extract_receipt(pdf_bytes(True))
        self.assertEqual(r["transaction_id"],"123456789012")
        self.assertEqual(r["amount"],"9000.00")
        self.assertEqual(r["source"],"PDF text")

    @unittest.skipUnless(ocr_available(),"Tesseract not installed")
    def test_actual_image_ocr(self):
        r=extract_receipt(image_bytes())
        self.assertEqual(r["transaction_id"],"123456789012")
        self.assertEqual(r["amount"],"9000.00")

    @unittest.skipUnless(ocr_available(),"Tesseract not installed")
    def test_scanned_pdf_ocr(self):
        with fitz.open() as doc:
            page=doc.new_page(width=600,height=325)
            page.insert_image(page.rect,stream=image_bytes())
            result=extract_receipt(doc.tobytes())
        self.assertEqual(result["transaction_id"],"123456789012")
        self.assertEqual(result["amount"],"9000.00")
        self.assertIn("OCR",result["source"])

    def test_invalid_documents(self):
        for extractor in (extract_paper, extract_receipt):
            with self.assertRaises(DocumentError):
                extractor(b"not a document")

class APITests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.db=Path(self.temp.name)/"test.sqlite3"
        self.app=create_app(self.db,PASSWORD)
        self.client=httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app),base_url="http://test")
        self.addAsyncCleanup(self.client.aclose)
        self.addCleanup(self.temp.cleanup)
    async def login(self):
        r=await self.client.post("/api/admin/login",json={"password":PASSWORD})
        self.assertEqual(r.status_code,200,r.text)
        self.assertIn("HttpOnly",r.headers["set-cookie"])
    def event(self,fees=None,open=True):
        return {"name":"Example Research Event","description":"Synthetic test","currency":"INR","fees":fees or {"student":9000,"academic":10000,"industry":12000,"attendee":0},"open":open}
    def payload(self,event_id="demo",**kwargs):
        return {**{"event_id":event_id,"category":"student","name":"Jane Example","email":"jane@example.org","affiliation":"Example University",
                   "paper_id":"PAPER-001","title":PAPER_TEXT,"authors":"Jane Researcher","author_email":"jane@example.org","author_affiliations":"Example University","consent":True},**kwargs}
    async def send(self,payload,paper=True,receipt=False):
        files={}
        if paper: files["paper"]=("test.pdf",pdf_bytes(),"application/pdf")
        if receipt: files["receipt"]=("receipt.pdf",pdf_bytes(True),"application/pdf")
        return await self.client.post("/api/submissions",data={"payload":json.dumps(payload)},files=files)
    @patch.dict(os.environ,{"GROBID_URL":"http://localhost:8070"})
    async def test_api_grobid_default_and_local_override(self):
        files={"file":("paper.pdf",pdf_bytes(),"application/pdf")}
        with patch("src.parser.paper.parse_pdf_with_grobid",side_effect=RuntimeError("offline")) as service:
            first=await self.client.post("/api/extract/paper",files=files)
            self.assertEqual(first.json()["pipeline"][:4],["validating","grobid","fallback","local_pdf"])
            local=await self.client.post("/api/extract/paper",files=files,data={"allow_grobid":"false"})
            self.assertNotIn("grobid",local.json()["pipeline"])
            receipt=await self.client.post("/api/extract/receipt",files={"file":("receipt.pdf",pdf_bytes(True),"application/pdf")})
            self.assertEqual(receipt.json()["source"],"PDF text")
            service.assert_called_once()

    async def test_fee_decides_receipt_requirement(self):
        await self.login()
        event=(await self.client.post("/api/admin/events",json=self.event())).json()
        payment={"transaction_id":"UTR1234567890","amount":"9000"}
        for category in ("student","attendee"):
            paid=category=="student"
            payload=self.payload(event["id"],category=category)
            invalid=await self.send({**payload,**payment},paper=paid,receipt=not paid)
            self.assertEqual(invalid.status_code,422,invalid.text)
            if not paid:
                metadata=await self.send({**payload,**payment},paper=False)
                self.assertEqual(metadata.status_code,422,metadata.text)
                valid=await self.send(payload,paper=False)
                self.assertEqual(valid.status_code,201,valid.text)
                detail=await self.client.get("/api/admin/submissions/"+valid.json()["id"])
                self.assertEqual(detail.json()["payment_status"],"not_required")
                self.assertNotIn("receipt",detail.json()["documents"])
        paid_attendee=(await self.client.post("/api/admin/events",json=self.event(fees={"student":0,"academic":0,"industry":0,"attendee":50}))).json()
        missing=await self.send(self.payload(paid_attendee["id"],category="attendee"),paper=False)
        self.assertEqual(missing.status_code,422)

    async def test_public_pages_and_health(self):
        for path in ("/","/registration","/registration?view=tools","/status","/admin","/assets/app.js","/assets/styles.css"):
            self.assertEqual((await self.client.get(path)).status_code,200)
        r=await self.client.get("/api/health")
        self.assertEqual(r.json()["status"],"ok")
        self.assertEqual(r.json()["workflow_version"],2)
        self.assertIn("Content-Security-Policy",r.headers)
    async def test_protected_routes_and_origin(self):
        for path in ("/api/admin/submissions","/api/admin/export","/api/admin/session"):
            self.assertEqual((await self.client.get(path)).status_code,401)
        r=await self.client.post("/api/admin/login",json={"password":PASSWORD},headers={"Origin":"https://evil.example"})
        self.assertEqual(r.status_code,403)
        self.assertEqual((await self.client.post("/api/admin/login",json={"password":"wrong"})).status_code,401)
    async def test_full_paid_flow_and_persistence(self):
        await self.login()
        r=await self.client.post("/api/admin/events",json=self.event())
        self.assertEqual(r.status_code,201,r.text)
        eid=r.json()["id"]
        payload=self.payload(eid,transaction_id="123456789012",amount="9000",payment_method="UPI")
        response=await self.send(payload,paper=True,receipt=True)
        self.assertEqual(response.status_code,201,response.text)
        reg=response.json()
        self.assertEqual(reg["status"],"pending")
        duplicate=await self.send(payload,paper=True,receipt=True)
        self.assertEqual(duplicate.status_code,409)
        duplicate_tx=await self.send({**payload,"paper_id":"PAPER-002"},paper=True,receipt=True)
        self.assertEqual(duplicate_tx.status_code,409)
        lookup=await self.client.post("/api/status",json={"id":reg["id"],"tracking_code":reg["tracking_code"]})
        self.assertEqual(lookup.json()["status"],"pending")
        self.assertNotIn("email",lookup.json())
        detail=await self.client.get("/api/admin/submissions/"+reg["id"])
        self.assertEqual(set(detail.json()["documents"]),{"paper","receipt"})
        dl=await self.client.get("/api/admin/submissions/"+reg["id"]+"/documents/paper")
        self.assertTrue(dl.content.startswith(b"%PDF-"))
        denied=await self.client.patch("/api/admin/submissions/"+reg["id"],json={"status":"approved","version":detail.json()["version"],"note":""})
        self.assertEqual(denied.status_code,409)
        verified=await self.client.patch("/api/admin/submissions/"+reg["id"]+"/payment",json={"status":"verified","note":"Synthetic official records checked.","version":detail.json()["version"]})
        self.assertEqual(verified.status_code,200,verified.text)
        review=await self.client.patch("/api/admin/submissions/"+reg["id"],json={"status":"approved","note":"Payment confirmed manually.","version":verified.json()["version"]})
        self.assertEqual(review.status_code,200,review.text)
        self.assertEqual(len(review.json()["history"]),2)
        exported=await self.client.get("/api/admin/export")
        self.assertIn(reg["id"],exported.text)
        self.assertNotIn(reg["tracking_code"],exported.text)
        r=await self.client.post("/api/admin/logout")
        self.assertEqual(r.status_code,200)
        self.assertEqual((await self.client.get("/api/admin/submissions/"+reg["id"]+"/documents/paper")).status_code,401)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app(self.db,PASSWORD)),base_url="http://test") as fresh:
            r=await fresh.post("/api/status",json={"id":reg["id"],"tracking_code":reg["tracking_code"]})
            self.assertEqual(r.json()["status"],"approved")
            bad=await fresh.post("/api/status",json={"id":reg["id"],"tracking_code":"incorrect-private-token"})
            self.assertEqual(bad.status_code,404)
    async def test_invalid_and_free_attendee(self):
        r=await self.send(self.payload(),paper=False)
        self.assertEqual(r.status_code,422,r.text)
        r=await self.send(self.payload(category="attendee",paper_id="",title="",authors="",author_email="",author_affiliations=""),paper=False)
        self.assertEqual(r.status_code,201,r.text)
        await self.login()
        event=(await self.client.post("/api/admin/events",json=self.event())).json()
        r=await self.send(self.payload(event["id"],transaction_id="123456789012",amount="99"),receipt=True)
        self.assertEqual(r.status_code,422,r.text)
        r=await self.client.put("/api/admin/events/"+event["id"],json={**self.event(open=False),"version":event["version"]})
        self.assertEqual(r.status_code,200,r.text)
        r=await self.send(self.payload(event["id"]))
        self.assertEqual(r.status_code,409,r.text)
    async def test_private_accepted_paper_list(self):
        await self.login()
        r=await self.client.post("/api/admin/events",json={**self.event({"student":0,"academic":0,"industry":0,"attendee":0}),"accepted_paper_ids":["ACCEPTED-01"]})
        self.assertEqual(r.status_code,201,r.text)
        eid=r.json()["id"]
        public=await self.client.get("/api/events")
        self.assertNotIn("accepted_paper_ids",public.text)
        r=await self.send(self.payload(eid,paper_id="unknown-id"))
        self.assertEqual(r.status_code,422,r.text)
        r=await self.send(self.payload(eid,paper_id="accepted-01"))
        self.assertEqual(r.status_code,201,r.text)

    async def test_cloud_export_never_reports_partial_success(self):
        await self.login()
        r=await self.send(self.payload())
        self.assertEqual(r.status_code,201,r.text)
        ident=r.json()["id"]
        with patch("src.registration.cloud.configured",return_value=False):
            r=await self.client.post(f"/api/admin/submissions/{ident}/export-google")
            self.assertEqual(r.status_code,503)
        with patch("src.registration.cloud.configured",return_value=True), patch("src.registration.cloud.sync_submission",side_effect=RuntimeError("partial")):
            r=await self.client.post(f"/api/admin/submissions/{ident}/export-google")
            self.assertEqual(r.status_code,502)
        with patch("src.registration.cloud.configured",return_value=True), patch("src.registration.cloud.sync_submission",return_value={"exported":True,"folder_url":"https://drive.google.com/example"}):
            r=await self.client.post(f"/api/admin/submissions/{ident}/export-google")
            self.assertEqual(r.status_code,200)
            self.assertTrue(r.json()["exported"])
        self.assertEqual((await self.client.get(f"/api/admin/submissions/{ident}")).status_code,200)

    async def test_idempotency_recovery_and_duplicate_attendee(self):
        payload=self.payload(category="attendee",paper_id="",title="",authors="",author_email="",author_affiliations="")
        key="a"*64
        body={"payload":json.dumps(payload),"submission_key":key,"event_version":1}
        first,second=await asyncio.gather(*[self.client.post("/api/submissions",data=body) for _ in range(2)])
        self.assertEqual(first.status_code,201,first.text)
        self.assertEqual(second.status_code,201,second.text)
        self.assertEqual(first.json(),second.json())
        recovered=await self.client.post("/api/submissions/recover",json={"submission_key":key})
        self.assertEqual(recovered.json(),first.json())
        wrong=await self.client.post("/api/submissions/recover",json={"submission_key":"b"*64})
        self.assertEqual(wrong.status_code,404)
        changed=await self.client.post("/api/submissions",data={**body,"payload":json.dumps({**payload,"name":"Different Person"})})
        self.assertEqual(changed.status_code,409)
        duplicate=await self.client.post("/api/submissions",data={**body,"submission_key":"c"*64})
        self.assertEqual(duplicate.status_code,409)
        await self.login()
        self.assertEqual((await self.client.get("/api/admin/submissions")).json()["total"],1)
        await self.client.put("/api/admin/events/demo",json={**self.event(open=False),"version":1})
        replay=await self.client.post("/api/submissions",data=body)
        self.assertEqual(replay.json(),first.json())

    async def test_guarded_review_correction_and_reopen(self):
        await self.login()
        response=await self.send(self.payload())
        reg=response.json(); ident=reg["id"]; path="/api/admin/submissions/"+ident
        self.assertEqual(response.status_code,201)
        initial=(await self.client.get(path)).json()
        invalid=await self.client.patch(path,json={"status":"resubmitted","version":initial["version"]})
        self.assertEqual(invalid.status_code,409)
        required_note=await self.client.patch(path,json={"status":"needs_changes","version":initial["version"]})
        self.assertEqual(required_note.status_code,422)
        needs=await self.client.patch(path,json={"status":"needs_changes","note":"Update title","version":initial["version"]})
        self.assertEqual(needs.status_code,200,needs.text)
        stale=await self.client.patch(path,json={"status":"approved","version":initial["version"]})
        self.assertEqual(stale.status_code,409)
        bad=await self.client.post("/api/corrections/details",json={"id":ident,"tracking_code":"wrong-token-in-audit-123"})
        self.assertEqual(bad.status_code,404)
        details=await self.client.post("/api/corrections/details",json={"id":ident,"tracking_code":reg["tracking_code"]})
        self.assertEqual(details.status_code,200,details.text)
        self.assertNotIn("payment_note",details.json())
        self.assertEqual(set(details.json()["conference"]), {"date","venue","contact","description"})
        payload=self.payload(title="Updated synthetic title")
        version=details.json()["version"]
        correction={"payload":json.dumps(payload),"ident":ident,"tracking_code":reg["tracking_code"],"version":version}
        result=await self.client.post("/api/corrections",data=correction)
        self.assertEqual(result.status_code,200,result.text)
        self.assertEqual(result.json()["status"],"resubmitted")
        self.assertEqual((await self.client.get(path)).json()["documents"],["paper"])
        self.assertEqual((await self.client.post("/api/corrections",data=correction)).status_code,409)
        approve=await self.client.patch(path,json={"status":"approved","version":result.json()["version"]})
        self.assertEqual(approve.status_code,200,approve.text)
        rejected=await self.client.patch(path,json={"status":"rejected","note":"Not permitted directly","version":approve.json()["version"]})
        self.assertEqual(rejected.status_code,409)
        reopen=await self.client.patch(path,json={"status":"pending","action":"reopen","note":"Reopen for audit","version":approve.json()["version"]})
        self.assertEqual(reopen.status_code,200,reopen.text)
        self.assertEqual(reopen.json()["status"],"pending")

    async def test_event_lifecycle_revision_and_stale_submission(self):
        await self.login()
        config={**self.event(),"status":"draft"}
        e=(await self.client.post("/api/admin/events",json=config)).json()
        self.assertEqual(e["status"],"draft")
        self.assertNotIn(e["id"],[x["id"] for x in (await self.client.get("/api/events")).json()])
        url="/api/admin/events/"+e["id"]
        bad=await self.client.put(url,json={**config,"status":"completed","version":e["version"]})
        self.assertEqual(bad.status_code,409)
        opened=(await self.client.put(url,json={**config,"status":"open","version":e["version"]})).json()
        self.assertTrue(opened["open"])
        stale=await self.client.put(url,json={**config,"status":"closed","version":e["version"]})
        self.assertEqual(stale.status_code,409)
        old_form=await self.client.post("/api/submissions",data={"payload":json.dumps(self.payload(e["id"])),"event_version":e["version"]})
        self.assertEqual(old_form.status_code,409)
        closed=(await self.client.put(url,json={**config,"status":"closed","version":opened["version"]})).json()
        completed=(await self.client.put(url,json={**config,"status":"completed","version":closed["version"]})).json()
        archived=(await self.client.put(url,json={**config,"status":"archived","version":completed["version"]})).json()
        self.assertEqual(archived["status"],"archived")
        self.assertEqual((await self.client.put(url,json={**config,"status":"open","version":archived["version"]})).status_code,409)

    async def test_durable_export_failure_and_staleness(self):
        await self.login();reg=(await self.send(self.payload())).json();path="/api/admin/submissions/"+reg["id"]
        def partial(*args,**kwargs):
            kwargs["progress"]("uploading_paper",True)
            raise RuntimeError("remote interrupted")
        with patch("src.registration.cloud.configured",return_value=True),patch("src.registration.cloud.sync_submission",side_effect=partial):
            self.assertEqual((await self.client.post(path+"/export-google")).status_code,502)
        record=(await self.client.get(path)).json()
        self.assertEqual(record["export"]["state"],"partially_exported")
        with patch("src.registration.cloud.configured",return_value=True),patch("src.registration.cloud.sync_submission",return_value={"exported":True,"folder_url":"https://drive.google.com/example"}):
            done=await self.client.post(path+"/export-google")
            self.assertEqual(done.json()["export"]["state"],"exported")
        review=await self.client.patch(path,json={"status":"approved","version":record["version"]})
        self.assertEqual(review.json()["export"]["state"],"out_of_sync")
        from src.registration.storage import Store
        self.assertEqual(Store(self.db).submission(reg["id"])["export"]["state"],"out_of_sync")

    @patch.dict(os.environ,{"GROBID_URL":""})
    async def test_published_document_tool_samples(self):
        samples_path=Path(__file__).resolve().parent.parent/"frontend"/"samples"
        cases=[
            ("paper","sample-paper.pdf","Local PDF"),
            ("paper","sample-scanned-paper.pdf","Local PDF + OCR"),
            ("receipt","sample-receipt.png","Tesseract OCR"),
            ("receipt","sample-receipt.jpg","Tesseract OCR"),
            ("receipt","sample-receipt.pdf","PDF text"),
            ("receipt","sample-scanned-receipt.pdf","PDF text + OCR"),
        ]
        for kind,name,source in cases:
            with self.subTest(sample=name):
                downloaded=await self.client.get("/assets/samples/"+name)
                self.assertEqual(downloaded.status_code,200)
                self.assertEqual(downloaded.content,(samples_path/name).read_bytes())
                if "OCR" in source and not ocr_available():
                    continue
                result=await self.client.post("/api/extract/"+kind,files={"file":(name,downloaded.content,downloaded.headers["content-type"])})
                self.assertEqual(result.status_code,200,result.text)
                fields=result.json()
                self.assertEqual(fields["source"],source)
                if kind=="paper":
                    self.assertEqual(fields["title"].casefold(),"Robust Document Extraction for Research Portals".casefold())
                    self.assertEqual(fields["authors"],["Alice M. Turner","Daniel K. Lee"])
                    self.assertIn("alice@example.org",fields["emails"])
                    self.assertIn("Example University",fields["affiliations"])
                    self.assertIn("synthetic paper",fields["abstract"])
                    self.assertIn("OCR",fields["keywords"])
                else:
                    self.assertEqual(fields["transaction_id"],"TEST12345678901")
                    self.assertEqual(fields["utr_number"],"123456789012")
                    self.assertEqual(fields["amount"],"1250.50")
                    self.assertEqual(fields["currency"],"INR")
                    self.assertEqual(fields["date"],"2026-01-15")
                    self.assertEqual(fields["payment_method"],"UPI")
                    self.assertEqual(fields["status"],"SUCCESS")
        # Parsing tools must not create submission records.
        await self.login()
        self.assertEqual((await self.client.get("/api/admin/submissions")).json()["total"],0)

    async def test_extraction_routes(self):
        for kind,data in (("paper",pdf_bytes()),("receipt",pdf_bytes(True))):
            r=await self.client.post("/api/extract/"+kind,files={"file":("test.pdf",data,"application/pdf")})
            self.assertEqual(r.status_code,200,r.text)
        r=await self.client.post("/api/extract/paper",files={"file":("bad.pdf",b"fake","application/pdf")})
        self.assertEqual(r.status_code,422,r.text)
if __name__=="__main__":
    unittest.main()
