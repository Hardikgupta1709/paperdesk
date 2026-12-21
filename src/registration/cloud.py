"""Optional, explicit Google Drive/Sheets backup. SQLite remains authoritative.

The organizer's configured folder and spreadsheet are never shared automatically.
Retrying an export finds previously created files and the existing spreadsheet row.
"""
from __future__ import annotations

import io
import json
import os

SCOPES=["https://www.googleapis.com/auth/drive","https://www.googleapis.com/auth/spreadsheets"]

def configured():
    return bool(os.getenv("GOOGLE_DRIVE_FOLDER_ID") and os.getenv("GOOGLE_SHEET_ID") and (
        os.getenv("GOOGLE_SERVICE_ACCOUNT_JSON") or all(os.getenv(k) for k in (
            "GOOGLE_OAUTH_REFRESH_TOKEN","GOOGLE_OAUTH_CLIENT_ID","GOOGLE_OAUTH_CLIENT_SECRET"))))


def services():
    from google.oauth2 import service_account
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build
    if os.getenv("GOOGLE_SERVICE_ACCOUNT_JSON"):
        credentials=service_account.Credentials.from_service_account_info(
            json.loads(os.environ["GOOGLE_SERVICE_ACCOUNT_JSON"]),scopes=SCOPES)
    else:
        credentials=Credentials(token=None,refresh_token=os.environ["GOOGLE_OAUTH_REFRESH_TOKEN"],
            client_id=os.environ["GOOGLE_OAUTH_CLIENT_ID"],client_secret=os.environ["GOOGLE_OAUTH_CLIENT_SECRET"],
            token_uri="https://oauth2.googleapis.com/token",scopes=SCOPES)
    return build("drive","v3",credentials=credentials,cache_discovery=False),build("sheets","v4",credentials=credentials,cache_discovery=False)


def quote(value):
    return value.replace("\\","\\\\").replace("'","\\'")


def sync_submission(store, ident, *, record=None, documents=None, progress=None):
    progress = progress or (lambda phase, touched=False: None)
    if not configured():
        raise RuntimeError("Cloud export is not configured.")
    from googleapiclient.http import MediaIoBaseUpload
    record=record or store.submission(ident)
    if not record:
        raise ValueError("Registration not found")
    progress("authenticating")
    drive,sheets=services()
    root=os.environ["GOOGLE_DRIVE_FOLDER_ID"]
    spreadsheet=os.environ["GOOGLE_SHEET_ID"]
    files=drive.files()

    def find(parent,name):
        response=files.list(q=f"'{quote(parent)}' in parents and name = '{quote(name)}' and trashed = false",
                            fields="files(id,name,webViewLink,mimeType)",pageSize=2,supportsAllDrives=True,includeItemsFromAllDrives=True).execute()
        candidates=response.get("files",[])
        if len(candidates)>1:
            raise RuntimeError("Conflicting Google Drive export names")
        return candidates[0] if candidates else None

    progress("locating_folder")
    folder=find(root,ident)
    if folder is None:
        progress("creating_folder",True)
        folder=files.create(body={"name":ident,"mimeType":"application/vnd.google-apps.folder","parents":[root]},
                            fields="id,webViewLink,mimeType",supportsAllDrives=True).execute()
    elif folder.get("mimeType")!="application/vnd.google-apps.folder":
        raise RuntimeError("Export folder name is already used by a non-folder file")
    folder_id=folder["id"]

    def upload(name,mime,content):
        existing=find(folder_id,name)
        media=MediaIoBaseUpload(io.BytesIO(content),mimetype=mime,resumable=False)
        if existing:
            if existing.get("mimeType")!=mime:
                raise RuntimeError("Export filename conflict")
            return files.update(fileId=existing["id"],media_body=media,fields="id,webViewLink",supportsAllDrives=True).execute()
        return files.create(body={"name":name,"parents":[folder_id]},media_body=media,
                            fields="id,webViewLink",supportsAllDrives=True).execute()

    manifest={}
    for kind,mime,content in (documents if documents is not None else [(k,*store.document(ident,k)) for k in record["documents"]]):
        progress("uploading_"+kind,True)
        suffix={"application/pdf":"pdf","image/png":"png","image/jpeg":"jpg"}[mime]
        name=f"{kind}.{suffix}"
        uploaded=upload(name,mime,content)
        manifest[kind]={"name":name,"drive_file_id":uploaded["id"]}
    progress("uploading_registration",True)
    upload("registration.json","application/json",json.dumps({**record,"exported_documents":manifest},ensure_ascii=False,indent=2).encode())

    # Use a dedicated worksheet, preserving unrelated sheets and using RAW values.
    progress("reconciling_sheet",True)
    properties=sheets.spreadsheets().get(spreadsheetId=spreadsheet,fields="sheets(properties(title))").execute()
    tab="Paperdesk"
    if not any(item["properties"]["title"]==tab for item in properties.get("sheets",[])):
        sheets.spreadsheets().batchUpdate(spreadsheetId=spreadsheet,body={"requests":[{"addSheet":{"properties":{"title":tab}}}]}).execute()
    values=sheets.spreadsheets().values()
    fields=["id","event_name","created","status","category","name","email","affiliation","paper_id","title","transaction_id","amount","currency","review_note"]
    row=[record.get(key,"") for key in fields]+[folder.get("webViewLink") or f"https://drive.google.com/drive/folders/{folder_id}"]
    existing=values.get(spreadsheetId=spreadsheet,range=f"{tab}!A1:A").execute().get("values",[])
    if not existing:
        values.update(spreadsheetId=spreadsheet,range=f"{tab}!A1:O1",valueInputOption="RAW",body={"values":[fields+["drive_folder"]]}).execute()
    elif existing[0]!=["id"]:
        raise RuntimeError("Paperdesk worksheet header does not match")
    matching=[i+1 for i,r in enumerate(existing) if r and r[0]==ident]
    if len(matching)>1:
        raise RuntimeError("Duplicate spreadsheet rows require organizer review")
    if matching:
        number=matching[0]
        values.update(spreadsheetId=spreadsheet,range=f"{tab}!A{number}:O{number}",valueInputOption="RAW",body={"values":[row]}).execute()
    else:
        values.append(spreadsheetId=spreadsheet,range=f"{tab}!A:O",valueInputOption="RAW",insertDataOption="INSERT_ROWS",body={"values":[row]}).execute()
    progress("remote_complete",True)
    return {"exported":True,"folder_url":row[-1]}
