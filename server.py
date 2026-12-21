"""Conference-neutral, same-origin registration API and frontend."""
from __future__ import annotations

import csv
import hmac
import io
import logging
import os
import re
import sqlite3
import threading
from decimal import Decimal
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile, Depends
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator
from starlette.concurrency import run_in_threadpool

from src.parser.documents import DocumentError, MAX_PDF_BYTES, MAX_RECEIPT_BYTES, open_pdf, validate_receipt, ocr_available
from src.parser.image_extractor import extract_receipt
from src.parser.paper import extract_paper
from src.registration.storage import Store, CATEGORIES, fingerprint
from src.registration.workflows import (ReviewState, EventState, PaymentState, TransitionError, SlidingWindowLimiter, ExtractionGate)
from src.registration import cloud

ROOT = Path(__file__).resolve().parent
LOG = logging.getLogger("paperdesk")
Category = Literal["student","academic","industry","attendee"]
State = ReviewState


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

class EventConfig(StrictModel):
    name: str = Field(min_length=2, max_length=120)
    description: str = Field(default="", max_length=2000)
    date: str = Field(default="", max_length=100)
    venue: str = Field(default="", max_length=180)
    contact: str = Field(default="", max_length=180)
    currency: Literal["INR","USD","EUR","GBP"] = "INR"
    fees: dict[Category, float]
    payment_url: str = Field(default="", max_length=1000)
    open: bool = True
    status: EventState | None = None
    version: int | None = Field(default=None, ge=1)
    accepted_paper_ids: list[str] = Field(default_factory=list,max_length=10000)

    @field_validator("accepted_paper_ids")
    @classmethod
    def paper_ids(cls, values):
        values = [item.strip().upper() for item in values if item.strip()]
        if any(len(item)>100 for item in values):
            raise ValueError("Accepted paper IDs must be at most 100 characters.")
        return list(dict.fromkeys(values))

    @field_validator("fees")
    @classmethod
    def validate_fees(cls, value):
        if set(value) != set(CATEGORIES) or any(not 0 <= v <= 1_000_000 or Decimal(str(v)).as_tuple().exponent < -2 for v in value.values()):
            raise ValueError("Provide a non-negative fee with at most two decimals for each category.")
        return value

    @field_validator("payment_url")
    @classmethod
    def validate_url(cls, value):
        if value:
            parsed = urlsplit(value)
            if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
                raise ValueError("Use a valid HTTPS payment URL.")
        return value


class Registration(StrictModel):
    event_id: str = Field(min_length=1, max_length=80)
    category: Category
    name: str = Field(min_length=2, max_length=150)
    email: str = Field(min_length=3, max_length=254)
    affiliation: str = Field(min_length=2, max_length=300)
    phone: str = Field(default="", max_length=40)
    nationality: str = Field(default="", max_length=100)
    paper_id: str = Field(default="", max_length=100)
    title: str = Field(default="", max_length=500)
    authors: str = Field(default="", max_length=2000)
    author_email: str = Field(default="", max_length=254)
    author_affiliations: str = Field(default="", max_length=2000)
    abstract: str = Field(default="", max_length=5000)
    keywords: str = Field(default="", max_length=500)
    transaction_id: str = Field(default="", max_length=80)
    amount: str = Field(default="", max_length=30)
    payment_method: str = Field(default="", max_length=80)
    payment_date: str = Field(default="", max_length=80)
    consent: Literal[True]

    @field_validator("email","author_email")
    @classmethod
    def valid_email(cls,value):
        if value and not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+",value):
            raise ValueError("Enter a valid email address.")
        return value


class Login(StrictModel):
    password: str = Field(min_length=1,max_length=256)

class Lookup(StrictModel):
    id: str = Field(min_length=1,max_length=80)
    tracking_code: str = Field(min_length=16,max_length=100)

class Review(StrictModel):
    status: State
    note: str = Field(default="",max_length=2000)
    version: int = Field(ge=1)
    action: Literal["decide", "reopen", "note"] = "decide"

class PaymentDecision(StrictModel):
    status: PaymentState
    note: str = Field(min_length=1,max_length=2000)
    version: int = Field(ge=1)

class Recovery(StrictModel):
    submission_key: str = Field(pattern=r"^[A-Za-z0-9_-]{32,128}$")


def create_app(db_path=None, admin_password=None):
    app = FastAPI(title="Paperdesk Registration API", version="2.0", docs_url=None, redoc_url=None, openapi_url=None)
    store = Store(db_path or os.getenv("DATABASE_PATH", str(ROOT/"instance"/"paperdesk.sqlite3")))
    secret = admin_password if admin_password is not None else os.getenv("ADMIN_PASSWORD","")
    cookie_secure = os.getenv("COOKIE_SECURE","false").lower()=="true"
    limiter = SlidingWindowLimiter({"/api/admin/login":(5,300), "/api/extract/paper":(10,60), "/api/extract/receipt":(10,60), "/api/submissions":(12,60), "/api/status":(20,60), "/api/submissions/recover":(20,60), "/api/corrections/details":(20,60), "/api/corrections":(12,60)})
    slots = ExtractionGate(2)
    export_lock = threading.Lock()
    app.state.store = store
    app.mount("/assets", StaticFiles(directory=ROOT/"frontend"), name="assets")

    @app.middleware("http")
    async def safety(request: Request, call_next):
        path = request.url.path
        if request.method in ("POST","PUT","PATCH","DELETE"):
            if (origin := request.headers.get("origin")):
                expected = os.getenv("APP_ORIGIN") or f"{request.url.scheme}://{request.url.netloc}"
                if origin.rstrip("/") != expected.rstrip("/"):
                    return JSONResponse({"detail":"Cross-origin request denied."},403)
            raw_len = request.headers.get("content-length")
            if raw_len is None and "multipart/form-data" in request.headers.get("content-type",""):
                return JSONResponse({"detail":"Content-Length is required."},411)
            try:
                if raw_len is not None and (int(raw_len)<0 or int(raw_len)>22*1024*1024):
                    return JSONResponse({"detail":"Request is too large."},413)
            except ValueError:
                return JSONResponse({"detail":"Invalid request length."},400)
            admission, retry = limiter.admit(request.client.host if request.client else "unknown",path)
            if admission != "ready":
                return JSONResponse({"detail":"Too many requests. Try again shortly."},429,headers={"Retry-After":str(retry)})
        response = await call_next(request)
        response.headers["X-Content-Type-Options"]="nosniff"
        response.headers["X-Frame-Options"]="DENY"
        response.headers["Referrer-Policy"]="no-referrer"
        response.headers["Permissions-Policy"]="camera=(), microphone=(), geolocation=()"
        response.headers["Content-Security-Policy"]="default-src 'self'; script-src 'self'; style-src 'self'; font-src 'self'; img-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
        if path.startswith("/api/"):
            response.headers["Cache-Control"]="no-store"
        return response

    @app.exception_handler(TransitionError)
    async def invalid_transition(request, exc):
        return JSONResponse({"detail":str(exc)},status_code=409)

    @app.exception_handler(DocumentError)
    async def bad_document(request, exc):
        return JSONResponse({"detail":str(exc)}, status_code=422)

    @app.exception_handler(sqlite3.OperationalError)
    async def storage_error(request, exc):
        LOG.error("Storage operation failed: %s",type(exc).__name__)
        return JSONResponse({"detail":"Storage is temporarily unavailable. Please retry."},503)

    def admin(request: Request):
        if not secret or len(secret)<12:
            raise HTTPException(503,"Organizer access is not configured. Set ADMIN_PASSWORD (at least 12 characters).")
        if not store.valid_session(request.cookies.get("paperdesk_session")):
            raise HTTPException(401,"Sign in as an organizer.")

    async def read_upload(file, max_bytes):
        if not file:
            return b""
        data = await file.read(max_bytes+1)
        if len(data)>max_bytes:
            raise HTTPException(413,"File exceeds the allowed size.")
        return data

    async def extract(call,*args):
        if not slots.acquire():
            raise HTTPException(429,"Extraction is busy. Try again shortly.")
        try:
            return await run_in_threadpool(call,*args)
        finally:
            slots.release()

    @app.get("/")
    @app.get("/registration")
    @app.get("/status")
    @app.get("/admin")
    def frontend():
        return FileResponse(ROOT/"frontend"/"index.html",headers={"Cache-Control":"no-cache"})

    @app.get("/api/health")
    def health():
        with store.connect() as db:
            db.execute("SELECT 1")
        return {"status":"ok","workflow_version":2,"ocr":ocr_available(),"grobid_configured":bool(os.getenv("GROBID_URL"))}

    @app.get("/api/events")
    def events():
        return [{k:v for k,v in e.items() if k not in ("accepted_paper_ids","allowed_statuses")} for e in store.events() if e["status"] not in ("draft","archived")]

    @app.post("/api/extract/paper")
    async def paper(file: UploadFile=File(...), allow_grobid: bool=Form(True)):
        return await extract(extract_paper,await read_upload(file,MAX_PDF_BYTES),allow_grobid)

    @app.post("/api/extract/receipt")
    async def receipt(file: UploadFile=File(...)):
        return await extract(extract_receipt,await read_upload(file,MAX_RECEIPT_BYTES))

    def parse_registration(payload):
        try:
            return Registration.model_validate_json(payload).model_dump()
        except ValidationError as exc:
            errors=[f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in exc.errors()]
            raise HTTPException(422,"; ".join(errors))

    def validate_documents(data,event,paper_bytes,receipt_bytes):
        fee=Decimal(str(event["fees"][data["category"]]))
        docs=[]
        if data["category"]!="attendee":
            missing=[field for field in ("paper_id","title","authors","author_email","author_affiliations") if not data[field]]
            if missing or not paper_bytes:
                raise HTTPException(422,"Complete the accepted paper details and upload a PDF.")
            allowed=event.get("accepted_paper_ids",[])
            if allowed and data["paper_id"].strip().upper() not in allowed:
                raise HTTPException(422,"The paper ID is not on the event acceptance list. Contact the organizer.")
        else:
            # Attendee entries do not carry paper information.
            for field in ("paper_id","title","authors","author_email","author_affiliations","abstract","keywords"):
                data[field]=""
            paper_bytes=b""
        if paper_bytes:
            with open_pdf(paper_bytes):
                pass
            docs.append(("paper","application/pdf",paper_bytes))
        if fee>0:
            if not receipt_bytes or not data["transaction_id"] or not data["amount"]:
                raise HTTPException(422,"Paid registrations require a receipt, transaction ID and amount.")
            if not (receipt_bytes and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9/._-]{5,79}",data["transaction_id"]) and re.fullmatch(r"\d{1,8}(?:\.\d{1,2})?",data["amount"])):
                raise HTTPException(422,"Provide a valid transaction ID, amount and receipt together.")
            amount=Decimal(data["amount"])
            if amount<=0 or amount<fee:
                raise HTTPException(422,"The reported payment amount is below the registration fee.")
            docs.append(("receipt",validate_receipt(receipt_bytes),receipt_bytes))
        else:
            if receipt_bytes or any(data[field] for field in ("transaction_id","amount","payment_method","payment_date")):
                raise HTTPException(422,"Free registrations do not accept payment details or receipts.")
        return docs

    @app.post("/api/submissions",status_code=201)
    async def submit(payload: str=Form(...), paper: UploadFile|None=File(None), receipt: UploadFile|None=File(None), submission_key: str|None=Form(None), event_version: int|None=Form(None)):
        data=parse_registration(payload)
        paper_bytes=await read_upload(paper,MAX_PDF_BYTES)
        receipt_bytes=await read_upload(receipt,MAX_RECEIPT_BYTES)
        if submission_key and not re.fullmatch(r"[A-Za-z0-9_-]{32,128}",submission_key):
            raise HTTPException(422,"Invalid submission recovery key.")
        if submission_key and event_version is None:
            raise HTTPException(422,"An event version is required with a submission recovery key.")
        signature=fingerprint(data,paper_bytes,receipt_bytes,event_version) if submission_key else None
        if submission_key:
            previous=store.recover(submission_key,signature)
            if previous:return previous
        event=store.event(data["event_id"])
        if not event or not event["open"]:
            raise HTTPException(409,"Registration for this event is unavailable.")
        if event_version is not None and event["version"]!=event_version:
            raise HTTPException(409,"Event settings changed. Reload and review the latest fee and currency.")
        docs=validate_documents(data,event,paper_bytes,receipt_bytes)
        try:
            return store.create(event,data,docs,submission_key,signature)
        except sqlite3.IntegrityError:
            raise HTTPException(409,"This paper ID or transaction ID has already been registered for this event.")

    @app.post("/api/submissions/recover")
    def recover(data: Recovery):
        result=store.recover(data.submission_key)
        if not result:raise HTTPException(404,"No committed registration found for this recovery key yet.")
        return result

    @app.post("/api/corrections/details")
    def correction_details(data: Lookup):
        result=store.correction(data.id.upper(),data.tracking_code)
        if not result:raise HTTPException(404,"Registration not found. Check both tracking values.")
        event=store.event(result["event_id"])
        result["conference"]={key:event.get(key,"") for key in ("date","venue","contact","description")}
        return result

    @app.post("/api/corrections")
    async def submit_correction(payload: str=Form(...), ident: str=Form(...), tracking_code: str=Form(...), version: int=Form(...), paper: UploadFile|None=File(None), receipt: UploadFile|None=File(None)):
        ident=ident.strip().upper()
        original=store.correction(ident,tracking_code)
        if not original:raise HTTPException(404,"Registration not found. Check both tracking values.")
        if original["version"]!=version:raise TransitionError("The registration changed. Reload the correction form.")
        data=parse_registration(payload)
        if data["event_id"]!=original["event_id"] or data["category"]!=original["category"]:
            raise TransitionError("Event and category cannot be changed during corrections.")
        event=store.event(original["event_id"])
        # Honor the original fee/currency snapshot, even if registration is closed.
        event={**event,"fees":{**event["fees"],original["category"]:original["expected_amount"]}}
        paper_bytes=await read_upload(paper,MAX_PDF_BYTES) if paper else ((store.document(ident,"paper") or (None,b""))[1])
        receipt_bytes=await read_upload(receipt,MAX_RECEIPT_BYTES) if receipt else b""
        if not receipt and original["expected_amount"]>0:
            receipt_bytes=(store.document(ident,"receipt") or (None,b""))[1]
        docs=validate_documents(data,event,paper_bytes,receipt_bytes)
        try:
            result=store.correct(ident,tracking_code,version,data,docs)
        except sqlite3.IntegrityError:
            raise HTTPException(409,"This paper ID or transaction ID has already been registered for this event.")
        if not result:raise HTTPException(404,"Registration not found.")
        return result

    @app.post("/api/status")
    def status(data: Lookup):
        result=store.lookup(data.id.upper(),data.tracking_code)
        if not result:
            raise HTTPException(404,"Registration not found. Check both tracking values.")
        return result

    @app.post("/api/admin/login")
    def login(data: Login):
        if not secret or len(secret)<12:
            raise HTTPException(503,"Organizer access is not configured. Set ADMIN_PASSWORD (at least 12 characters).")
        if not hmac.compare_digest(data.password.encode(),secret.encode()):
            raise HTTPException(401,"Incorrect organizer password.")
        response=JSONResponse({"authenticated":True})
        response.set_cookie("paperdesk_session",store.session(),httponly=True,secure=cookie_secure,samesite="strict",max_age=8*3600,path="/")
        return response

    @app.post("/api/admin/logout")
    def logout(request: Request):
        store.logout(request.cookies.get("paperdesk_session"))
        response=JSONResponse({"authenticated":False})
        response.delete_cookie("paperdesk_session",path="/")
        return response

    @app.get("/api/admin/session",dependencies=[Depends(admin)])
    def session():
        return {"authenticated":True}

    @app.get("/api/admin/events",dependencies=[Depends(admin)])
    def admin_events():
        return store.events()

    @app.post("/api/admin/events",dependencies=[Depends(admin)],status_code=201)
    def create_event(data: EventConfig):
        return store.save_event(data.model_dump(mode="json",exclude={"version"}))

    @app.put("/api/admin/events/{event_id}",dependencies=[Depends(admin)])
    def edit_event(event_id: str,data: EventConfig):
        result=store.save_event(data.model_dump(mode="json",exclude={"version"}),event_id,data.version)
        if not result:raise HTTPException(404,"Event not found.")
        return result

    @app.get("/api/admin/submissions",dependencies=[Depends(admin)])
    def submissions(event_id: str="",status: str="",search: str="",limit: int=50,offset: int=0):
        return store.list_submissions(event_id[:80],status[:20],search[:150],max(1,min(limit,100)),max(offset,0))

    @app.get("/api/admin/export",dependencies=[Depends(admin)])
    def export(event_id: str="",status: str="",search: str=""):
        output=io.StringIO()
        fields=["id","event_name","created","status","category","name","email","affiliation","phone","nationality","paper_id","title","authors","author_email","author_affiliations","transaction_id","amount","currency","expected_amount","payment_method","payment_date","payment_status","payment_note","version","review_note"]
        writer=csv.DictWriter(output,fieldnames=fields)
        writer.writeheader()
        offset=0
        while True:
            rows=store.list_submissions(event_id[:80],status[:20],search[:150],500,offset)["items"]
            for row in rows:
                safe={}
                for key in fields:
                    value=str(row.get(key,""))
                    safe[key]="'"+value if value.lstrip().startswith(("=","+","-","@")) else value
                writer.writerow(safe)
            if len(rows)<500:
                break
            offset+=500
        return Response(output.getvalue(),media_type="text/csv",headers={"Content-Disposition":"attachment; filename=registrations.csv"})

    @app.get("/api/admin/submissions/{ident}",dependencies=[Depends(admin)])
    def detail(ident: str):
        result=store.submission(ident)
        if not result:
            raise HTTPException(404,"Registration not found.")
        return result

    @app.patch("/api/admin/submissions/{ident}",dependencies=[Depends(admin)])
    def review(ident: str,data: Review):
        if data.action=="decide" and data.status in ("rejected","needs_changes") and not data.note:
            raise HTTPException(422,"A review note is required for this decision.")
        result=store.review(ident,data.status.value,data.note,data.version,data.action)
        if not result:
            raise HTTPException(404,"Registration not found.")
        return result

    @app.patch("/api/admin/submissions/{ident}/payment",dependencies=[Depends(admin)])
    def payment(ident: str,data: PaymentDecision):
        result=store.verify_payment(ident,data.status.value,data.note,data.version)
        if not result:raise HTTPException(404,"Registration not found.")
        return result

    @app.get("/api/admin/cloud",dependencies=[Depends(admin)])
    def cloud_status():
        return {"configured":cloud.configured()}

    @app.post("/api/admin/submissions/{ident}/export-google",dependencies=[Depends(admin)])
    def export_google(ident: str):
        if not store.submission(ident):
            raise HTTPException(404,"Registration not found.")
        if not cloud.configured():
            raise HTTPException(503,"Google export is not configured.")
        if not export_lock.acquire(blocking=False):
            raise HTTPException(429,"Another cloud export is in progress.")
        try:
            started=store.start_export(ident)
            if not started:raise HTTPException(404,"Registration not found.")
            attempt,record,documents=started
            try:
                result=cloud.sync_submission(store,ident,record=record,documents=documents,progress=lambda phase,touched=False:store.export_progress(ident,attempt,phase,touched))
                if not result.get("exported"):raise RuntimeError("Export completion not confirmed")
                state=store.finish_export(ident,attempt,True,result.get("folder_url",""))
                return {**result,"export":state}
            except Exception as exc:
                LOG.warning("Cloud export failed: %s",type(exc).__name__)
                store.finish_export(ident,attempt,False)
                raise HTTPException(502,"Google export did not complete. The local registration is safe; check export status and retry.")
        finally:
            export_lock.release()

    @app.get("/api/admin/submissions/{ident}/documents/{kind}",dependencies=[Depends(admin)])
    def download(ident: str,kind: Literal["paper","receipt"]):
        result=store.document(ident,kind)
        if not result:
            raise HTTPException(404,"Document not found.")
        mime,content=result
        suffix={"application/pdf":"pdf","image/png":"png","image/jpeg":"jpg"}[mime]
        return Response(content,media_type=mime,headers={"Content-Disposition":f'attachment; filename="{ident}-{kind}.{suffix}"'})
    return app


# Uvicorn factory mode avoids creating a database on import during tests.
