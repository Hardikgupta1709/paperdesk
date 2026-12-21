"""Migration, admission and durable workflow transitions in isolated databases."""
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from src.registration.storage import Store,digest
from src.registration.workflows import SlidingWindowLimiter,ExtractionGate,TransitionError
from src.parser.workflow import Pipeline,PAPER,RECEIPT,RETRY


class WorkflowTests(unittest.TestCase):
    def test_limiter_and_gate(self):
        now=[0]
        limiter=SlidingWindowLimiter({'/test':(2,10)},clock=lambda:now[0])
        self.assertEqual(limiter.admit('client','/test')[0],'ready')
        self.assertEqual(limiter.admit('client','/test')[0],'ready')
        self.assertEqual(limiter.admit('client','/test')[0],'rate_limited')
        now[0]=10
        self.assertEqual(limiter.admit('client','/test')[0],'ready')
        gate=ExtractionGate(2)
        self.assertTrue(gate.acquire());self.assertTrue(gate.acquire());self.assertFalse(gate.acquire())
        gate.release();self.assertTrue(gate.acquire());gate.release();gate.release()

    def test_parser_transition_policies(self):
        p=Pipeline(PAPER)
        with self.assertRaises(RuntimeError):p.move('complete')
        for state in ('grobid','fallback','local_pdf','ocr','metadata','partial'):p.move(state)
        self.assertEqual(p.state,'partial')
        p=Pipeline(RECEIPT)
        for state in ('image_decode','ocr','extract_fields','complete'):p.move(state)
        self.assertEqual(p.state,'complete')
        p=Pipeline(RETRY,'idle')
        for state in ('requesting','retry_wait','requesting','succeeded'):p.move(state)
        self.assertEqual(p.state,'succeeded')

    def test_legacy_database_migration(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'legacy.sqlite3'
            with sqlite3.connect(path) as db:
                db.executescript('''CREATE TABLE events(id TEXT PRIMARY KEY,config TEXT NOT NULL,created TEXT NOT NULL);
                    CREATE TABLE submissions(id TEXT PRIMARY KEY,event_id TEXT NOT NULL REFERENCES events(id),created TEXT NOT NULL,updated TEXT NOT NULL,status TEXT NOT NULL,category TEXT NOT NULL,name TEXT NOT NULL,email TEXT NOT NULL,title TEXT NOT NULL,paper_key TEXT,transaction_key TEXT,token_hash TEXT NOT NULL,data TEXT NOT NULL,review_note TEXT NOT NULL DEFAULT '',UNIQUE(event_id,paper_key),UNIQUE(event_id,transaction_key));
                    CREATE TABLE documents(submission_id TEXT REFERENCES submissions(id) ON DELETE CASCADE,kind TEXT NOT NULL,mime TEXT NOT NULL,content BLOB NOT NULL,PRIMARY KEY(submission_id,kind));
                    CREATE TABLE reviews(submission_id TEXT REFERENCES submissions(id),created TEXT NOT NULL,status TEXT NOT NULL,note TEXT NOT NULL);''')
                config={'name':'Legacy conference','open':True,'fees':{'student':100,'academic':100,'industry':100,'attendee':100},'currency':'INR'}
                data={'event_name':'Legacy conference','category':'student','expected_amount':100,'currency':'INR','email':'legacy@example.invalid'}
                db.execute('INSERT INTO events VALUES(?,?,?)',('legacy',json.dumps(config),'2026-01-01'))
                db.execute('INSERT INTO submissions VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)',('REG-LEGACY','legacy','2026-01-01','2026-01-01','approved','student','Legacy Example','legacy@example.invalid','Title','P-1','TX-1',digest('synthetic-legacy-private-code'),json.dumps(data),'Original approval'))
                db.execute('INSERT INTO documents VALUES(?,?,?,?)',('REG-LEGACY','receipt','application/pdf',b'synthetic original receipt bytes'))
                db.execute('INSERT INTO reviews VALUES(?,?,?,?)',('REG-LEGACY','2026-01-01','approved','Original approval'))
            store=Store(path)
            result=store.submission('REG-LEGACY')
            self.assertEqual(result['status'],'approved');self.assertEqual(result['payment_status'],'awaiting_verification')
            self.assertEqual(result['version'],1);self.assertEqual(result['history'][0]['note'],'Original approval')
            self.assertEqual(store.lookup('REG-LEGACY','synthetic-legacy-private-code')['status'],'approved')
            self.assertEqual(store.document('REG-LEGACY','receipt')[1],b'synthetic original receipt bytes')
            self.assertEqual(store.event('legacy')['status'],'open')
            self.assertEqual(len(Store(path).submission('REG-LEGACY')['payment_history']),1)

    def test_interrupted_export_lease_recovery(self):
        with tempfile.TemporaryDirectory() as d:
            store=Store(Path(d)/'state.sqlite3')
            event=store.event('demo');data={'event_id':'demo','category':'attendee','name':'Synthetic','email':'lease@example.invalid','title':'','paper_id':'','transaction_id':''}
            ident=store.create(event,data,[])['id']
            attempt,_,_=store.start_export(ident)
            with self.assertRaises(TransitionError):store.start_export(ident)
            store.export_progress(ident,attempt,'uploading_registration',True)
            with store.connect() as db:db.execute('UPDATE cloud_exports SET lease_until=0 WHERE submission_id=?',(ident,))
            self.assertEqual(Store(store.path).submission(ident)['export']['state'],'partially_exported')
            resumed,_,_=store.start_export(ident)
            self.assertNotEqual(attempt,resumed)
            with self.assertRaises(TransitionError):store.export_progress(ident,attempt,'reconciling_sheet',True)
            state=store.finish_export(ident,resumed,True,'https://drive.google.com/example')
            self.assertEqual(state['state'],'exported')
