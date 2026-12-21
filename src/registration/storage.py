"""SQLite workflow persistence; transitions and version checks are transactional."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from .workflows import (
    ReviewState, EventState, PaymentState, ExportState, TransitionError,
    EVENT_TRANSITIONS, allowed_event, allowed_review, allowed_payment, check_review, check_correction, check_export,
)

CATEGORIES = ("student", "academic", "industry", "attendee")
STATUSES = tuple(x.value for x in ReviewState)
EXPORT_LEASE = 900


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def tracking_token(key, ident):
    # A client-generated recovery key is a bearer secret. Only its hash is stored.
    return hmac.new(key.encode(), ("paperdesk-tracking-v1:"+ident).encode(), hashlib.sha256).hexdigest()


def fingerprint(data, paper, receipt, event_version):
    raw = json.dumps([data, hashlib.sha256(paper).hexdigest(), hashlib.sha256(receipt).hexdigest(), event_version], sort_keys=True, separators=(",", ":"))
    return digest(raw)


class Store:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS events (id TEXT PRIMARY KEY, config TEXT NOT NULL, created TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS submissions (
                  id TEXT PRIMARY KEY, event_id TEXT NOT NULL REFERENCES events(id),
                  created TEXT NOT NULL, updated TEXT NOT NULL, status TEXT NOT NULL,
                  category TEXT NOT NULL, name TEXT NOT NULL, email TEXT NOT NULL,
                  title TEXT NOT NULL, paper_key TEXT, transaction_key TEXT,
                  token_hash TEXT NOT NULL, data TEXT NOT NULL, review_note TEXT NOT NULL DEFAULT '',
                  UNIQUE(event_id,paper_key), UNIQUE(event_id,transaction_key)
                );
                CREATE INDEX IF NOT EXISTS submission_event_status ON submissions(event_id,status);
                CREATE TABLE IF NOT EXISTS documents (submission_id TEXT REFERENCES submissions(id) ON DELETE CASCADE,
                    kind TEXT NOT NULL, mime TEXT NOT NULL, content BLOB NOT NULL, PRIMARY KEY(submission_id,kind));
                CREATE TABLE IF NOT EXISTS reviews (submission_id TEXT REFERENCES submissions(id), created TEXT NOT NULL, status TEXT NOT NULL, note TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS sessions (token_hash TEXT PRIMARY KEY, expires INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS payment_reviews (submission_id TEXT NOT NULL REFERENCES submissions(id), created TEXT NOT NULL, status TEXT NOT NULL, note TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS cloud_exports (submission_id TEXT PRIMARY KEY REFERENCES submissions(id), state TEXT NOT NULL,
                    phase TEXT NOT NULL, attempt TEXT NOT NULL, source_version INTEGER NOT NULL, exported_version INTEGER,
                    lease_until INTEGER NOT NULL, remote_touched INTEGER NOT NULL DEFAULT 0, folder_url TEXT NOT NULL DEFAULT '', updated TEXT NOT NULL, error TEXT NOT NULL DEFAULT '');
            """)
            # Additive migration: old registrations and their credentials remain intact.
            db.execute("BEGIN IMMEDIATE")
            self._column(db, "events", "version", "INTEGER NOT NULL DEFAULT 1")
            self._column(db, "submissions", "version", "INTEGER NOT NULL DEFAULT 1")
            new_payment = self._column(db, "submissions", "payment_status", "TEXT NOT NULL DEFAULT 'not_required'")
            self._column(db, "submissions", "payment_note", "TEXT NOT NULL DEFAULT ''")
            self._column(db, "submissions", "request_key_hash", "TEXT")
            self._column(db, "submissions", "request_fingerprint", "TEXT")
            db.execute("CREATE UNIQUE INDEX IF NOT EXISTS submission_request_key ON submissions(request_key_hash) WHERE request_key_hash IS NOT NULL")
            db.execute("CREATE INDEX IF NOT EXISTS attendee_email ON submissions(event_id,category,email COLLATE NOCASE)")
            if new_payment:
                db.execute("UPDATE submissions SET payment_status='awaiting_verification' WHERE EXISTS (SELECT 1 FROM documents WHERE submission_id=submissions.id AND kind='receipt')")
                db.execute("INSERT INTO payment_reviews SELECT id,updated,payment_status,'Migrated existing record; no payment verification inferred.' FROM submissions")
            if db.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 0:
                self._save_event(db, "demo", {"name":"Academic Conference", "description":"Example registration event. Organizers can customize or close it from the admin dashboard.",
                    "date":"", "venue":"", "currency":"INR", "fees":{k:0 for k in CATEGORIES}, "payment_url":"", "contact":"", "open":True, "status":"open"})
        if os.name != "nt":
            self.path.chmod(0o600)

    @staticmethod
    def _column(db, table, column, declaration):
        if column not in {r["name"] for r in db.execute(f"PRAGMA table_info({table})")}:
            db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {declaration}")
            return True
        return False

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        try:
            with db:
                yield db
        finally:
            db.close()

    @staticmethod
    def _event(row):
        if not row:
            return None
        config = json.loads(row["config"])
        state = config.get("status", "open" if config.get("open") else "closed")
        return {**config, "id":row["id"], "version":row["version"], "status":state, "open":state=="open", "allowed_statuses":allowed_event(state)}

    def _save_event(self, db, event_id, config):
        db.execute("INSERT INTO events(id,config,created,version) VALUES (?,?,?,1) ON CONFLICT(id) DO UPDATE SET config=excluded.config,version=events.version+1", (event_id,json.dumps(config),now()))

    def events(self):
        with self.connect() as db:
            return [self._event(r) for r in db.execute("SELECT * FROM events ORDER BY created,id")]

    def event(self, event_id):
        with self.connect() as db:
            return self._event(db.execute("SELECT * FROM events WHERE id=?", (event_id,)).fetchone())

    @staticmethod
    def _version(row, expected):
        if expected is None:
            raise TransitionError("A record version is required. Reload the record and retry.")
        if row["version"] != expected:
            raise TransitionError("The record changed since you opened it. Reload and review the latest version.")

    def save_event(self, config, event_id=None, version=None):
        config = dict(config)
        requested = config.get("status") or ("open" if config.get("open") else "closed")
        config.update(status=requested,open=requested=="open")
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if event_id:
                previous=self._event(db.execute("SELECT * FROM events WHERE id=?",(event_id,)).fetchone())
                if not previous:
                    return None
                self._version(previous,version)
                if previous["status"]=="archived" or (requested!=previous["status"] and requested not in EVENT_TRANSITIONS[previous["status"]]):
                    raise TransitionError(f"Cannot change an event from {previous['status']} to {requested}.")
            else:
                if requested not in ("draft","open","closed"):
                    raise TransitionError("Create an event as draft, open or closed.")
                event_id=uuid.uuid4().hex
            self._save_event(db,event_id,config)
            return self._event(db.execute("SELECT * FROM events WHERE id=?",(event_id,)).fetchone())

    @staticmethod
    def _recovery(row,key):
        return {"id":row["id"], "tracking_code":tracking_token(key,row["id"]), "status":row["status"], "created":row["created"]}

    def recover(self,key,request_fingerprint=None):
        if not key:
            return None
        with self.connect() as db:
            row=db.execute("SELECT * FROM submissions WHERE request_key_hash=?",(digest(key),)).fetchone()
            if not row:
                return None
            if request_fingerprint is not None and row["request_fingerprint"]!=request_fingerprint:
                raise TransitionError("This submission key was already used with different registration details. Recover the original registration.")
            return self._recovery(row,key)

    @staticmethod
    def _duplicate_attendee(db,data,exclude=""):
        if data["category"]=="attendee" and db.execute("SELECT 1 FROM submissions WHERE event_id=? AND category='attendee' AND email=? COLLATE NOCASE AND id<>?",(data["event_id"],data["email"],exclude)).fetchone():
            raise TransitionError("An attendee registration already exists for this email and event. Use your tracking credentials or contact the organizer.")

    def create(self,event,data,documents,key=None,request_fingerprint=None):
        ident="REG-"+uuid.uuid4().hex[:16].upper()
        token=tracking_token(key,ident) if key else secrets.token_urlsafe(24)
        timestamp=now()
        snapshot={**data,"event_name":event["name"],"currency":event["currency"],"expected_amount":event["fees"][data["category"]]}
        payment="awaiting_verification" if any(k=="receipt" for k,_,_ in documents) else "not_required"
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if key:
                existing=db.execute("SELECT * FROM submissions WHERE request_key_hash=?",(digest(key),)).fetchone()
                if existing:
                    if existing["request_fingerprint"]!=request_fingerprint:
                        raise TransitionError("This submission key was already used with different registration details.")
                    return self._recovery(existing,key)
            current=self._event(db.execute("SELECT * FROM events WHERE id=?",(event["id"],)).fetchone())
            if not current or not current["open"] or current["version"]!=event["version"]:
                raise TransitionError("Event settings changed. Reload and review the current registration fee.")
            self._duplicate_attendee(db,data)
            db.execute("""INSERT INTO submissions(id,event_id,created,updated,status,category,name,email,title,paper_key,transaction_key,token_hash,data,payment_status,request_key_hash,request_fingerprint)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", (ident,event["id"],timestamp,timestamp,"pending",data["category"],data["name"],data["email"],data["title"],data["paper_id"].strip().upper() or None,data["transaction_id"].strip().upper() or None,digest(token),json.dumps(snapshot),payment,digest(key) if key else None,request_fingerprint))
            db.executemany("INSERT INTO documents VALUES (?,?,?,?)",[(ident,k,m,c) for k,m,c in documents])
            db.execute("INSERT INTO reviews VALUES (?,?,?,?)",(ident,timestamp,"pending","Registration received."))
            self._initial_payment(db,ident,payment,timestamp,"Registration received.")
        return {"id":ident,"tracking_code":token,"status":"pending","created":timestamp}

    @staticmethod
    def _initial_payment(db,ident,payment,timestamp,note):
        if payment=="awaiting_verification":
            db.execute("INSERT INTO payment_reviews VALUES (?,?,?,?)",(ident,timestamp,"receipt_received",note))
        db.execute("INSERT INTO payment_reviews VALUES (?,?,?,?)",(ident,timestamp,payment,"Manual verification required." if payment=="awaiting_verification" else note))

    @staticmethod
    def serialize(row):
        if not row:
            return None
        return {**json.loads(row["data"]), **{k:row[k] for k in ("id","event_id","created","updated","status","review_note","version","payment_status","payment_note")}}

    @staticmethod
    def _export_view(row,version):
        if not row:
            return {"state":"not_exported","phase":"idle","exported_version":None,"updated":None,"error":""}
        result={k:row[k] for k in ("state","phase","exported_version","updated","error","folder_url","source_version")}
        if row["state"]=="exporting" and row["lease_until"]<=int(time.time()):
            result.update(state="partially_exported" if row["remote_touched"] else "failed",error="Previous export was interrupted. Retry to reconcile remote files.")
        elif row["state"]=="exported" and row["exported_version"]!=version:
            result["state"]="out_of_sync"
        return result

    def _detail(self,db,row):
        result=self.serialize(row)
        if result:
            ident=result["id"]
            result["documents"]=[r["kind"] for r in db.execute("SELECT kind FROM documents WHERE submission_id=?",(ident,))]
            result["history"]=[dict(r) for r in db.execute("SELECT created,status,note FROM reviews WHERE submission_id=? ORDER BY rowid",(ident,))]
            result["payment_history"]=[dict(r) for r in db.execute("SELECT created,status,note FROM payment_reviews WHERE submission_id=? ORDER BY rowid",(ident,))]
            result["allowed_review_statuses"]=allowed_review(result["status"],result["expected_amount"]>0,result["payment_status"])
            result["can_reopen"]=result["status"] in ("approved","rejected","needs_changes")
            result["allowed_payment_statuses"]=allowed_payment(result["payment_status"],result["status"])
            result["export"]=self._export_view(db.execute("SELECT * FROM cloud_exports WHERE submission_id=?",(ident,)).fetchone(),result["version"])
        return result

    def lookup(self,ident,token):
        with self.connect() as db:
            row=db.execute("SELECT * FROM submissions WHERE id=? AND token_hash=?",(ident,digest(token))).fetchone()
            if row:
                return {**{k:row[k] for k in ("id","status","created","updated","review_note","payment_status")},"event_name":json.loads(row["data"])["event_name"],"can_correct":row["status"]=="needs_changes"}
            return None

    def correction(self,ident,token):
        with self.connect() as db:
            db.execute("BEGIN")
            row=db.execute("SELECT * FROM submissions WHERE id=? AND token_hash=?",(ident,digest(token))).fetchone()
            if not row:
                return None
            if row["status"]!="needs_changes":
                raise TransitionError("This registration is not awaiting participant corrections.")
            r=self.serialize(row)
            r["documents"]=[x["kind"] for x in db.execute("SELECT kind FROM documents WHERE submission_id=?",(ident,))]
            # No internal payment notes/history/export or tracking hashes are exposed.
            r.pop("payment_note",None)
            return r

    def correct(self,ident,token,version,data,documents):
        timestamp=now()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row=db.execute("SELECT * FROM submissions WHERE id=? AND token_hash=?",(ident,digest(token))).fetchone()
            if not row:
                return None
            self._version(row,version)
            check_correction(row["status"])
            old=json.loads(row["data"])
            if data["event_id"]!=row["event_id"] or data["category"]!=row["category"]:
                raise TransitionError("Event and category cannot be changed during corrections.")
            # Acceptance eligibility is checked again while holding the write lock.
            event=self._event(db.execute("SELECT * FROM events WHERE id=?",(row["event_id"],)).fetchone())
            allowed=event.get("accepted_paper_ids",[])
            if data["category"]!="attendee" and allowed and data["paper_id"].strip().upper() not in allowed:
                raise TransitionError("The paper ID is no longer on the event acceptance list. Contact the organizer.")
            self._duplicate_attendee(db,data,ident)
            snapshot={**data,**{k:old[k] for k in ("event_name","currency","expected_amount")}}
            payment="awaiting_verification" if any(k=="receipt" for k,_,_ in documents) else "not_required"
            db.execute("UPDATE submissions SET updated=?,status='resubmitted',version=version+1,name=?,email=?,title=?,paper_key=?,transaction_key=?,data=?,review_note='',payment_status=?,payment_note='' WHERE id=?",(timestamp,data["name"],data["email"],data["title"],data["paper_id"].strip().upper() or None,data["transaction_id"].strip().upper() or None,json.dumps(snapshot),payment,ident))
            # A legacy free registration may already have a receipt. Preserve that
            # historical document when correcting the paper, without demanding payment.
            if old["expected_amount"] == 0:
                db.execute("DELETE FROM documents WHERE submission_id=? AND kind='paper'",(ident,))
            else:
                db.execute("DELETE FROM documents WHERE submission_id=?",(ident,))
            db.executemany("INSERT INTO documents VALUES (?,?,?,?)",[(ident,k,m,c) for k,m,c in documents])
            db.execute("INSERT INTO reviews VALUES (?,?,?,?)",(ident,timestamp,"resubmitted","Participant submitted corrections."))
            self._initial_payment(db,ident,payment,timestamp,"Participant submitted corrections.")
            self._mark_stale(db,ident)
            return {"id":ident,"status":"resubmitted","version":version+1}

    def list_submissions(self,event_id="",status="",search="",limit=50,offset=0):
        filters,params=[],[]
        for field,value in (("event_id",event_id),("status",status)):
            if value: filters.append(field+"=?");params.append(value)
        if search:
            filters.append("(name LIKE ? OR email LIKE ? OR title LIKE ? OR id LIKE ?)");params.extend(["%"+search+"%"]*4)
        where=" WHERE "+" AND ".join(filters) if filters else ""
        with self.connect() as db:
            db.execute("BEGIN")
            count=db.execute("SELECT COUNT(*) FROM submissions"+where,params).fetchone()[0]
            rows=db.execute("SELECT * FROM submissions"+where+" ORDER BY created DESC,id LIMIT ? OFFSET ?",[*params,limit,offset]).fetchall()
            return {"total":count,"items":[self.serialize(row) for row in rows]}

    def submission(self,ident):
        with self.connect() as db:
            db.execute("BEGIN")
            return self._detail(db,db.execute("SELECT * FROM submissions WHERE id=?",(ident,)).fetchone())

    def document(self,ident,kind):
        with self.connect() as db:
            row=db.execute("SELECT mime,content FROM documents WHERE submission_id=? AND kind=?",(ident,kind)).fetchone()
            return tuple(row) if row else None

    @staticmethod
    def _mark_stale(db,ident):
        db.execute("UPDATE cloud_exports SET state='out_of_sync',updated=? WHERE submission_id=? AND state='exported'",(now(),ident))

    def review(self,ident,state,note,version=None,action="decide"):
        timestamp=now()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row=db.execute("SELECT * FROM submissions WHERE id=?",(ident,)).fetchone()
            if not row:return None
            self._version(row,version)
            check_review(row["status"],state,action,note,json.loads(row["data"])["expected_amount"]>0,row["payment_status"])
            db.execute("UPDATE submissions SET status=?,review_note=?,updated=?,version=version+1 WHERE id=?",(state,note,timestamp,ident))
            db.execute("INSERT INTO reviews VALUES (?,?,?,?)",(ident,timestamp,state,note))
            self._mark_stale(db,ident)
            return self._detail(db,db.execute("SELECT * FROM submissions WHERE id=?",(ident,)).fetchone())

    def verify_payment(self,ident,state,note,version):
        timestamp=now()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row=db.execute("SELECT * FROM submissions WHERE id=?",(ident,)).fetchone()
            if not row:return None
            self._version(row,version)
            if not note or state not in allowed_payment(row["payment_status"],row["status"]):
                raise TransitionError("Payment transition is unavailable. Provide a verification reason, and reopen a finalized registration before changing payment.")
            db.execute("UPDATE submissions SET payment_status=?,payment_note=?,updated=?,version=version+1 WHERE id=?",(state,note,timestamp,ident))
            db.execute("INSERT INTO payment_reviews VALUES (?,?,?,?)",(ident,timestamp,state,note))
            self._mark_stale(db,ident)
            return self._detail(db,db.execute("SELECT * FROM submissions WHERE id=?",(ident,)).fetchone())

    def start_export(self,ident):
        attempt=secrets.token_hex(16)
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row=db.execute("SELECT * FROM submissions WHERE id=?",(ident,)).fetchone()
            if not row:return None
            old=db.execute("SELECT * FROM cloud_exports WHERE submission_id=?",(ident,)).fetchone()
            previous=self._export_view(old,row["version"])["state"]
            if previous=="exporting":
                raise TransitionError("A cloud export is already running for this registration.")
            check_export(previous,"exporting")
            remote_touched=int(previous=="partially_exported")
            db.execute("""INSERT INTO cloud_exports(submission_id,state,phase,attempt,source_version,lease_until,remote_touched,updated)
                VALUES (?,'exporting','authenticating',?,?,?,?,?) ON CONFLICT(submission_id) DO UPDATE SET state='exporting',phase='authenticating',attempt=excluded.attempt,source_version=excluded.source_version,lease_until=excluded.lease_until,remote_touched=excluded.remote_touched,updated=excluded.updated,error=''""",(ident,attempt,row["version"],int(time.time())+EXPORT_LEASE,remote_touched,now()))
            record=self._detail(db,row)
            docs=[tuple(x) for x in db.execute("SELECT kind,mime,content FROM documents WHERE submission_id=?",(ident,))]
            return attempt,record,docs

    def export_progress(self,ident,attempt,phase,remote_touched=False):
        with self.connect() as db:
            if db.execute("UPDATE cloud_exports SET phase=?,remote_touched=MAX(remote_touched,?),lease_until=?,updated=? WHERE submission_id=? AND attempt=? AND state='exporting'",(phase,int(remote_touched),int(time.time())+EXPORT_LEASE,now(),ident,attempt)).rowcount!=1:
                raise TransitionError("Export attempt is no longer active.")

    def finish_export(self,ident,attempt,success,folder_url=""):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row=db.execute("SELECT * FROM cloud_exports WHERE submission_id=? AND attempt=? AND state='exporting'",(ident,attempt)).fetchone()
            if not row:raise TransitionError("Export attempt is no longer active.")
            version=db.execute("SELECT version FROM submissions WHERE id=?",(ident,)).fetchone()[0]
            if success:
                state="exported" if version==row["source_version"] else "out_of_sync"
                check_export("exporting",state)
                db.execute("UPDATE cloud_exports SET state=?,phase='complete',exported_version=source_version,folder_url=?,lease_until=0,updated=?,error='' WHERE submission_id=?",(state,folder_url,now(),ident))
            else:
                state="partially_exported" if row["remote_touched"] else "failed"
                check_export("exporting",state)
                db.execute("UPDATE cloud_exports SET state=?,lease_until=0,updated=?,error=? WHERE submission_id=?",(state,now(),"Export did not complete; retry to reconcile remote files.",ident))
            return self._export_view(db.execute("SELECT * FROM cloud_exports WHERE submission_id=?",(ident,)).fetchone(),version)

    def session(self):
        token=secrets.token_urlsafe(32)
        with self.connect() as db:
            db.execute("DELETE FROM sessions WHERE expires<=?",(int(time.time()),))
            db.execute("INSERT INTO sessions VALUES (?,?)",(digest(token),int(time.time())+8*3600))
        return token

    def valid_session(self,token):
        if not token:return False
        with self.connect() as db:
            return bool(db.execute("SELECT 1 FROM sessions WHERE token_hash=? AND expires>?",(digest(token),int(time.time()))).fetchone())

    def logout(self,token):
        if token:
            with self.connect() as db:
                db.execute("DELETE FROM sessions WHERE token_hash=?",(digest(token),))
