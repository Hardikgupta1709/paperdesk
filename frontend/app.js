"use strict";
const main=document.querySelector("#main");
const {Machine,tables,LatestTask,requirements,publicRoute,selectedConference,filterEvents}=PaperdeskWorkflow;
const authState=new Machine("checking",tables.auth);
const paymentLabels={not_required:"Not required",awaiting_receipt:"Awaiting receipt",receipt_received:"Receipt received",awaiting_verification:"Awaiting verification",verified:"Verified",verification_failed:"Verification failed"};
const eventLabels={draft:"Draft",open:"Open",closed:"Closed",completed:"Completed",archived:"Archived"};
const exportLabels={not_exported:"Not exported",exporting:"Exporting",partially_exported:"Partially exported",exported:"Exported",failed:"Failed",out_of_sync:"Out of sync"};
const messageState=new Machine("hidden",tables.notification);
const healthState=new Machine("checking",tables.health);
const appTask=new LatestTask();
let adminDispose=()=>{};
const draftPrefix="paperdesk.draft.v1";
const draftKey=id=>draftPrefix+"."+id;
function loadDraft(id){
  try{
    const saved=JSON.parse(sessionStorage.getItem(draftKey(id))||sessionStorage.getItem(draftPrefix));
    if(saved?.event_id===id&&Object.hasOwn(categories,saved.category))return saved;
  }catch{}
}
function clearDraft(id){
  if(!id)return;
  try{
    sessionStorage.removeItem(draftKey(id));
    if(JSON.parse(sessionStorage.getItem(draftPrefix))?.event_id===id)sessionStorage.removeItem(draftPrefix);
  }catch{}
}
const pendingKeyName="paperdesk.pending-submission";
const storedKey=()=>{try{return sessionStorage.getItem(pendingKeyName)||"";}catch{return "";}};
const pendingEvent="paperdesk.pending-event";
function storeKey(key,eventId){
  try{
    if(key){
      sessionStorage.setItem(pendingKeyName,key);
      sessionStorage.setItem(pendingEvent,eventId);
    }else{
      sessionStorage.removeItem(pendingKeyName);
      sessionStorage.removeItem(pendingEvent);
    }
  }catch{}
}
const newKey=()=>Array.from(crypto.getRandomValues(new Uint8Array(32)),n=>n.toString(16).padStart(2,"0")).join("");
function received(result){
  try{clearDraft(sessionStorage.getItem(pendingEvent));}catch{}
  main.innerHTML=`<div class="narrow"><div class="panel"><div class="confirm-icon">${icon("Check")}</div><h1>Registration received</h1><p class="muted">Save both values below. The private tracking code is needed to track your registration and submit corrections.</p><label class="label">Registration ID</label><div class="code-box">${esc(result.id)}</div><label class="label">Private tracking code</label><div class="code-box">${esc(result.tracking_code)}</div><div class="actions"><button class="btn secondary" id="copy-tracking">${icon("Copy")} Copy tracking details</button><a href="/status" class="btn" id="done-tracking">Track submission ${icon("ArrowRight")}</a><button class="btn secondary" id="start-another">Start another registration</button></div></div></div>`;
  $("copy-tracking").onclick=async()=>{try{await navigator.clipboard.writeText(`Registration ID: ${result.id}\nTracking code: ${result.tracking_code}`);toast("Tracking details copied.");}catch{toast("Select and copy the tracking details manually.");}};
  $("done-tracking").onclick=()=>storeKey("");$("start-another").onclick=()=>{if(confirm("Have you saved the registration ID and tracking code?")){storeKey("");location.href="/";}};
}
function recoverRegistration(key){return api("/api/submissions/recover",json("POST",{submission_key:key}));}
function showRecovery(key){main.innerHTML=heading("Recover registration","Check whether your previous submission completed before starting over.")+`<div class="panel narrow"><div id="recover-error" role="status" hidden></div><div class="actions"><button class="btn" id="recover-check">Check previous submission</button><button class="btn secondary" id="recover-new" disabled>Start new registration</button></div></div>`;
  const task=new LatestTask();async function check(){const req=task.begin();busy($("recover-check"),true,"Checking…");$("recover-new").disabled=true;try{const result=await recoverRegistration(key);if(task.finish(req.id,true))received(result);}catch(e){if(!task.finish(req.id,false))return;notice("recover-error",e.status===404?"No committed registration found yet. Check again if the previous request may still be running. Starting over will clear this recovery key.":e.message,"warning");$("recover-new").disabled=e.status!==404;busy($("recover-check"),false);}}
  $("recover-check").onclick=check;$("recover-new").onclick=()=>{if(confirm("Start again? Only do this if the previous submission has finished or failed.")){storeKey("");location.href="/";}};check();
}
const categories={student:"Student / researcher",academic:"Academic",industry:"Industry participant",attendee:"Attendee only"};
const states={pending:"Pending review",approved:"Approved",needs_changes:"Needs changes",resubmitted:"Resubmitted",rejected:"Rejected"};
const esc=(s="")=>String(s??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const $=(id)=>document.getElementById(id);
const money=(n,c)=>new Intl.NumberFormat(undefined,{style:"currency",currency:c}).format(n);
const date=(value)=>value?new Date(value).toLocaleString(): "—";
const badge=(s)=>`<span class="badge ${esc(s)}">${esc(states[s]||s)}</span>`;
const field=(name,label,options={})=>`<div class="field ${options.full?"full":""}"><label for="${name}">${label}${options.required?' <span class="req">*</span>':""}</label>${options.textarea?`<textarea id="${name}" name="${name}" ${options.required?"required":""} maxlength="${options.max||2000}" placeholder="${esc(options.placeholder||"")}">${esc(options.value||"")}</textarea>`:`<input id="${name}" name="${name}" type="${options.type||"text"}" ${options.required?"required":""} maxlength="${options.max||300}" value="${esc(options.value||"")}" placeholder="${esc(options.placeholder||"")}">`}${options.help?`<small>${esc(options.help)}</small>`:""}</div>`;
const heading=(title,desc,action="")=>`<div class="page-heading"><div><h1>${title}</h1><p class="muted">${desc}</p></div>${action}</div>`;
const summary=(pairs)=>`<dl class="summary-list">${pairs.map(([k,v])=>`<dt>${esc(k)}</dt><dd>${esc(v||"—")}</dd>`).join("")}</dl>`;
async function api(path,options={}){
  const response=await fetch(path,{credentials:"same-origin",...options});
  const data=await response.json().catch(()=>({}));
  if(!response.ok){const d=data.detail;const e=new Error(typeof d==="string"?d:Array.isArray(d)?d.map(x=>x.msg).join("; "):"Request failed. Please retry.");e.status=response.status;if(response.status===401&&path.startsWith("/api/admin/")&&authState.state==="authenticated"){authState.send("EXPIRE");adminDispose();login("Your session expired. Sign in again.");}throw e;}
  return data;
}
function json(method,body){return {method,headers:{"Content-Type":"application/json"},body:JSON.stringify(body)};}
function notice(id,message,type="error"){const el=$(id);if(!el)return;el.textContent=message;el.className="notice "+type;el.hidden=!message;}
function busy(button,on,label){button.disabled=on;if(on){button.dataset.label=button.innerHTML;button.textContent=label||"Working…";}else{button.innerHTML=button.dataset.label||button.innerHTML;}}
function toast(message){const t=$("toast");messageState.send("SHOW");t.textContent=message;t.hidden=false;clearTimeout(toast.timer);toast.timer=setTimeout(()=>{messageState.send("HIDE");t.hidden=true;},3500);}
function safeURL(value){try{const u=new URL(value);return u.protocol==="https:"?u.href:"";}catch{return "";}}
const icon=name=>`<svg aria-hidden="true"><use href="/assets/lucide.svg#${name}"/></svg>`;
const queryParams=new URLSearchParams(location.search);
const path=publicRoute(location.pathname,queryParams);
if(path==="/events"&&location.pathname!=="/")history.replaceState(null,"","/");
const labels={"/events":"Events","/registration":"New submission","/tools":"Document tools","/status":"Track submission","/admin":"Organizer portal"};
function menu(open){
  $("menu").setAttribute("aria-expanded",String(open));
  $("menu").innerHTML=icon(open?"X":"Menu");
  $("navigation").classList.toggle("expanded",open);
}
$("menu").onclick=()=>menu(!$("navigation").classList.contains("expanded"));
document.addEventListener("keydown",e=>{if(e.key==="Escape"&&$("navigation").classList.contains("expanded")){menu(false);$("menu").focus();}});
function highlightRoute(route){
  document.title=(labels[route]||"Events")+" | Paperdesk";
  document.querySelectorAll("[data-route]").forEach(link=>{
    const active=link.dataset.route===(route==="/registration"?"/events":route);
    link.classList.toggle("active",active);
    if(active)link.setAttribute("aria-current",route==="/registration"?"location":"page");
    else link.removeAttribute("aria-current");
  });
}
highlightRoute(path);
let checkingHealth=false;
async function checkHealth(){
  if(checkingHealth)return null;checkingHealth=true;healthState.send("CHECK");
  let h=null;try{h=await api("/api/health");}catch{}finally{checkingHealth=false;}
  const compatible=h?.workflow_version===2;const online=h?.status==="ok"&&compatible;healthState.send(online?"UP":"DOWN");
  $("service-status").textContent=online?"Service online":h?.status==="ok"&&!compatible?"Server restart required":"Service unavailable";
  $("service-indicator").classList.toggle("online",online);$("service-indicator").classList.toggle("offline",!online);
  renderHealth(h);
  return h;
}
function renderHealth(h){
  const online=h?.status==="ok"&&h.workflow_version===2;
  if($("tool-health"))$("tool-health").innerHTML=h?healthRow("Local PDF extraction",online,"Ready","Unavailable")+healthRow("Tesseract OCR",h.ocr,"Ready","Not installed")+healthRow("GROBID",h.grobid_configured,"Configured","Optional · not configured"):"<small>Service unavailable. Retrying automatically.</small>";
}
const healthRequest=checkHealth();
setInterval(()=>{if(document.visibilityState!=="hidden")checkHealth();},30000);

const healthRow=(label,available,yes,no)=>`<div class="health-row"><span>${label}</span><span class="health-value ${available?"":"unavailable"}">${available?yes:no}</span></div>`;
function eventPrice(event){
  const fees=Object.values(event.fees).map(Number);
  const min=Math.min(...fees),max=Math.max(...fees);
  if(!max)return "Free registration";
  if(!min)return "Free and paid categories";
  return (min===max?"":"From ")+money(min,event.currency);
}
function eventDescription(event){
  if(event.id==="demo"&&event.description==="Example registration event. Organizers can customize or close it from the admin dashboard.")return "";
  return event.description?.trim()||"";
}
function conferenceDetails(event){
  const facts=[
    ["CalendarDays","Dates",event.date],
    ["MapPin","Venue",event.venue],
    ["UserRound","Organizer",event.contact]
  ].filter(([, ,value])=>value?.trim());
  const description=eventDescription(event);
  return `<h2>${esc(event.name)}</h2>
    ${facts.length?`<dl class="conference-facts">${facts.map(([symbol,label,value])=>
      `<div><dt>${icon(symbol)}${label}</dt><dd>${esc(value)}</dd></div>`).join("")}</dl>`:""}
    ${description?`<details class="conference-about"><summary>About the conference</summary><p>${esc(description)}</p></details>`:""}
    <div class="fee-summary"><span>${icon("Ticket")} Registration fee</span><strong id="fee-value" aria-live="polite"></strong></div>`;
}
function eventRow(event){
  const open=event.open;
  const draft=open&&loadDraft(event.id);
  const description=eventDescription(event);
  return `<article class="event-row">
    <div class="event-emblem">${icon("Landmark")}</div>
    <div class="event-info">
      <div class="event-title">
        <h2>${esc(event.name)}</h2>
        <span class="event-status ${open?"open":""}">${open?"Registration open":esc(eventLabels[event.status]||"Closed")}</span>
      </div>
      ${description?`<p class="description">${esc(description)}</p>`:""}
      <div class="event-facts">
        <span>${icon("CalendarDays")} ${esc(event.date||"Date to be announced")}</span>
        <span>${icon("MapPin")} ${esc(event.venue||"Venue to be announced")}</span>
        <span>${icon("Ticket")} ${esc(eventPrice(event))}</span>
      </div>
    </div>
    ${open?`<a class="btn submit-event" href="/registration?event=${encodeURIComponent(event.id)}">${draft?"Resume draft":"Start submission"} ${icon("ArrowRight")}</a>`:""}
  </article>`;
}
async function eventsPage(message=""){
  const events=await api("/api/events");
  document.body.classList.add("events-page");
  main.innerHTML=`
    <div id="campus" aria-hidden="true"><img src="/assets/campus.webp" alt="" fetchpriority="high"></div>
    <section id="events" aria-labelledby="events-title">
      <div class="events-heading">
        <h1 id="events-title">Conference events</h1>
        <div class="event-filters" role="search" aria-label="Events">
          <label class="event-search">${icon("Search")}<input type="search" id="event-query" aria-label="Search events" placeholder="Search events"></label>
          <label class="select-wrap event-filter">${icon("SlidersHorizontal")}
            <select id="availability" aria-label="Registration status">
              <option value="all">All events</option><option value="open">Open</option><option value="closed">Closed</option>
            </select>${icon("ChevronDown")}
          </label>
        </div>
      </div>
      ${message?`<p class="notice warning" role="status">${esc(message)}</p>`:""}
      ${storedKey()?`<button type="button" id="recover" class="btn secondary">${icon("RotateCcw")} Recover previous submission</button>`:""}
      <div id="event-results" aria-live="polite"></div>
    </section>`;
  const query=$("event-query"),filter=$("availability");
  function render(){
    const rows=filterEvents(events,query.value,filter.value);
    $("event-results").innerHTML=rows.map(eventRow).join("")||
      `<div class="no-events"><h2>${events.length?"No matching events":"No events are currently listed"}</h2>
       ${events.length?`<button type="button" class="btn secondary" id="clear-filter">${icon("RotateCcw")} Reset filters</button>`:""}</div>`;
    if($("clear-filter"))$("clear-filter").onclick=()=>{query.value="";filter.value="all";render();query.focus();};
  }
  query.oninput=filter.onchange=render;
  window.addEventListener("pageshow",event=>{
    if(event.persisted&&$("event-results"))render();
  });
  render();
  if($("recover"))$("recover").onclick=()=>{
    document.body.classList.remove("events-page");
    showRecovery(storedKey());
  };
  // A fresh visit gets the entrance animation. Returning from the form stays still.
  const navigation=performance.getEntriesByType("navigation")[0]?.type;
  const direct=!document.referrer||new URL(document.referrer).origin!==location.origin;
  if(navigation==="reload"||(direct&&navigation!=="back_forward")){
    const artwork=$("campus").querySelector("img");
    const reveal=()=>artwork.classList.add("enter");
    if(artwork.complete)reveal();else artwork.onload=reveal;
    $("events").classList.add("enter");
  }
}

// Service diagnostics remain in the structured result, outside the form.
function extractionWarnings(result){
  return (result.warnings||[]).filter(message=>!message.startsWith("GROBID "));
}
const extractionFields={
  paper:[["title","Paper title"],["authors","Authors"],["emails","Author emails"],["affiliations","Affiliations"],["abstract","Abstract"],["keywords","Keywords"],["publication_date","Publication date"]],
  receipt:[["transaction_id","Transaction ID"],["utr_number","UTR / reference"],["amount","Amount"],["currency","Currency"],["date","Payment date"],["time","Time"],["payment_method","Payment method"],["status","Receipt status"],["upi_id","UPI ID"],["bank_name","Bank name"]]
};
const sampleFiles={
  paper:[["sample-paper.pdf","Text PDF paper"],["sample-scanned-paper.pdf","Scanned paper (OCR)"]],
  receipt:[["sample-receipt.png","PNG payment receipt (OCR)"],["sample-receipt.jpg","JPEG payment receipt (OCR)"],["sample-receipt.pdf","Text PDF receipt"],["sample-scanned-receipt.pdf","Scanned PDF receipt (OCR)"]]
};
async function documentTools(){
  const mode=new Machine(new URLSearchParams(location.search).get("kind")==="receipt"?"receipt":"paper",tables.mode);
  let kind=mode.state;
  const flow=new Machine("empty",tables.extraction);
  let currentResult=null;
  main.innerHTML=heading("Document tools","")+
    `<div class="extraction-grid"><section class="panel"><h2>Document input</h2><div class="doc-types" role="group" aria-label="Document type"><button class="doc-type" id="mode-paper" type="button">${icon("FileText")} Research paper <small>PDF</small></button><button class="doc-type" id="mode-receipt" type="button">${icon("ReceiptText")} Payment receipt <small>PDF, PNG, JPEG</small></button></div>
    <div class="file-zone"><label for="tool-file">Choose a document</label><input id="tool-file" type="file"><div id="file-info" class="file-info"></div></div>
    <button class="btn" id="run-extraction" type="button">${icon("ScanText")} Extract details</button><div id="tool-error" role="alert" hidden></div>
    <div class="sample-area"><h3>Try a sample</h3><label class="label" for="sample-select">Sample document</label><div class="select-wrap"><select id="sample-select"></select>${icon("ChevronDown")}</div><div class="actions"><button class="btn secondary" id="run-sample" type="button">${icon("ScanText")} Run sample extraction</button><a class="btn ghost" id="download-sample" download>${icon("Download")} Download sample</a></div></div></section>
    <section class="panel result-panel" aria-label="Extraction results"><div class="result-header"><div><h2>Extraction results</h2></div><button class="btn secondary small" id="copy-json" type="button" hidden>${icon("Copy")} Copy JSON</button></div><div id="tool-result" aria-live="polite"></div><div id="tool-health"></div></section></div>`;
  const health=await healthRequest;
  renderHealth(health);
  const fileInput=$("tool-file");
  const sampleSelect=$("sample-select");
  const buttons=["mode-paper","mode-receipt","run-extraction","run-sample"];
  function setBusy(value){
    buttons.forEach(id=>$(id).disabled=value);fileInput.disabled=value;sampleSelect.disabled=value;
  }
  function clearResult(){
    currentResult=null;$("copy-json").hidden=true;
    $("tool-result").innerHTML='<div class="result-empty"><span class="result-icon" aria-hidden="true">'+icon("FileSearch")+'</span><h3>No document processed yet</h3></div>';
  }
  function setKind(value){
    if(flow.state==="processing")return;
    mode.send(value==="paper"?"PAPER":"RECEIPT");kind=mode.state;flow.send("CLEAR");
    $("mode-paper").setAttribute("aria-pressed",String(kind==="paper"));
    $("mode-receipt").setAttribute("aria-pressed",String(kind==="receipt"));
    fileInput.value="";fileInput.accept=kind==="paper"?".pdf,application/pdf":".png,.jpg,.jpeg,.pdf,application/pdf,image/png,image/jpeg";
    $("file-info").textContent=kind==="paper"?"PDF up to 12 MB":"PNG, JPEG or PDF up to 8 MB";
    sampleSelect.innerHTML=sampleFiles[kind].map(([name,label])=>`<option value="${name}">${label}</option>`).join("");
    updateSample();clearResult();notice("tool-error","");
  }
  function updateSample(){$("download-sample").href="/assets/samples/"+sampleSelect.value;}
  function renderResult(result,file,elapsed,sample){
    currentResult=result;
    const format=v=>Array.isArray(v)?v.join("; "):v??"";
    const items=extractionFields[kind].map(([key,label])=>[label,format(result[key])]);
    const populated=items.filter(([,value])=>String(value).trim()).length;
    const warnings=extractionWarnings(result);
    $("tool-result").innerHTML=`<div class="result-meta"><span class="badge ${populated?"open":""}">${populated?(flow.state==="partial"?"Extraction complete · review fields":"Extraction complete"):"No fields detected"}</span><span>${esc(result.source||"Document parser")}</span><span>${populated} / ${items.length} fields</span><span>${(elapsed/1000).toFixed(2)} s</span></div>${result.pipeline?`<p class="file-info">${esc(result.pipeline.map(x=>x.replaceAll("_"," ")).join(" → "))}</p>`:""}<p class="file-info">${sample?"Synthetic sample · ":""}${esc(file.name)}</p>${warnings.length?`<div class="notice warning">${esc(warnings.join(" "))}</div>`:""}<dl class="result-fields">${items.map(([label,value])=>`<div class="result-field"><dt>${esc(label)}</dt><dd>${String(value).trim()?esc(value):'<span class="muted">Not detected</span>'}</dd></div>`).join("")}</dl><details class="result-json"><summary>View structured JSON</summary><pre>${esc(JSON.stringify(result,null,2))}</pre></details>`;
    $("copy-json").hidden=false;
  }
  async function run(sample){
    let file=sample?null:fileInput.files[0];
    if(!sample&&!file){notice("tool-error","Choose a document first.","warning");return;}
    if(!flow.send("START"))return;
    setBusy(true);notice("tool-error","");currentResult=null;$("copy-json").hidden=true;
    $("tool-result").innerHTML='<div class="result-empty"><span class="result-icon" aria-hidden="true">'+icon("FileSearch")+'</span><h3>Extracting document…</h3><p>Reading text and running OCR where needed.</p></div>';
    const button=$(sample?"run-sample":"run-extraction");
    const originalLabel=button.innerHTML;button.textContent="Extracting…";
    try{
      if(sample){
        const name=sampleSelect.value;
        const response=await fetch("/assets/samples/"+name);
        if(!response.ok)throw new Error("Sample document could not be loaded.");
        const blob=await response.blob();file=new File([blob],name,{type:blob.type});
      }
      if(file.size>(kind==="paper"?12:8)*1024*1024)throw new Error("Selected file exceeds the upload size limit.");
      const fd=new FormData();fd.append("file",file);
      const start=performance.now(),result=await api("/api/extract/"+kind,{method:"POST",body:fd});
      flow.send(result.pipeline?.at(-1)==="partial"||extractionWarnings(result).length?"PARTIAL":"SUCCESS");
      renderResult(result,file,performance.now()-start,sample);
    }catch(e){flow.send("FAIL");clearResult();notice("tool-error",e.message);}
    finally{setBusy(false);button.innerHTML=originalLabel;}
  }
  $("mode-paper").onclick=()=>setKind("paper");$("mode-receipt").onclick=()=>setKind("receipt");
  sampleSelect.onchange=updateSample;
  fileInput.onchange=()=>{const f=fileInput.files[0];flow.send(f?"SELECT":"CLEAR");$("file-info").textContent=f?`${f.name} · ${Math.max(1,Math.round(f.size/1024))} KB`:"No document selected";clearResult();notice("tool-error","");};
  $("run-extraction").onclick=()=>run(false);$("run-sample").onclick=()=>run(true);
  $("copy-json").onclick=async()=>{if(currentResult){try{await navigator.clipboard.writeText(JSON.stringify(currentResult,null,2));toast("Extraction JSON copied.");}catch{toast("Open View structured JSON to copy the result.");}}};
  setKind(kind);
}
async function registration(correction=null){
  if(!correction&&storedKey()){showRecovery(storedKey());return;}
  const original=correction?.record;
  const selected=original?
    {...original.conference,id:original.event_id,name:original.event_name,currency:original.currency,fees:{[original.category]:original.expected_amount}}:
    selectedConference(await api("/api/events"),queryParams.get("event"));
  if(!selected){
    history.replaceState(null,"","/");
    highlightRoute("/events");
    return eventsPage("This event is no longer available for registration.");
  }
  const draft=!original&&loadDraft(selected.id);
  const selectField=(id,label,options)=>`<div class="field"><label for="${id}">${label} <span class="req">*</span></label>
    <div class="select-wrap"><select id="${id}" name="${id}" required>${options}</select>${icon("ChevronDown")}</div></div>`;
  main.innerHTML=`
    ${original?"":`<a class="all-events" href="/">${icon("ArrowLeft")} All events</a>`}
    <div class="page-heading">
      <h1>${original?"Revise submission":"New submission"}</h1>
      ${original?"":`<div class="draft-actions">
        <button class="icon-button" id="discard" title="Discard draft" aria-label="Discard draft" ${draft?"":"hidden"}>${icon("Trash2")}</button>
        <button class="btn secondary" id="save-draft" aria-label="Save draft" title="Save fields in this tab without file attachments">${icon("Save")} <span>Save draft</span></button>
      </div>`}
    </div>
    <ol class="step-list" tabindex="-1" aria-label="Submission progress">
      <li data-step="0"><span class="step-number"></span><span id="first-step">Paper &amp; authors</span></li>
      <li data-step="1"><span class="step-number"></span><span id="second-step">Participant &amp; payment</span></li>
      <li data-step="2"><span class="step-number"></span>Review &amp; submit</li>
    </ol>
    <div class="wizard">
      <form id="reg-form" novalidate>
        ${draft?'<div class="notice" id="restored">Draft restored. Files must be attached again.</div>':""}
        <section class="step" data-panel="0">
          <h2>Conference details</h2>
          <div class="fields">
            <div class="field">
              <span class="conference-label">Conference</span>
              <div class="chosen-event">${icon("Landmark")}<span>${esc(selected.name)}</span></div>
            </div>
            ${selectField("category","Registration category",Object.entries(categories).map(([k,v])=>`<option value="${k}">${v}</option>`).join(""))}
          </div>
          <div id="paper-group">
            <h2>Manuscript <span class="req">*</span></h2>
            <p class="upload-hint">Upload your PDF to fill in paper and author details automatically. Review them before submitting.</p>
            <label class="drop-zone" id="paper-zone" for="paper">
              <input id="paper" type="file" aria-label="Manuscript PDF" accept=".pdf,application/pdf">
              <span class="upload-icon">${icon("CloudUpload")}</span>
              <span id="upload-label">Drag and drop your paper here or <strong>browse files</strong></span>
              <small id="upload-size">PDF only &middot; Maximum 12 MB</small>
            </label>
            <div class="file-actions" id="paper-actions" hidden>
              <button class="btn secondary small" id="extract-paper" type="button">${icon("ScanText")} Extract again</button>
              <button class="icon-button" id="remove-paper" type="button" title="Remove selected PDF" aria-label="Remove selected PDF">${icon("Trash2")}</button>
            </div>
            <div id="paper-result" role="status" hidden></div>
            <div id="paper-extra" hidden></div>
            <h2>Paper information</h2>
            <div class="fields">
              ${field("paper_id","Paper ID",{required:true,max:100,full:true,placeholder:"ID assigned by the conference"})}
              ${field("title","Paper title",{required:true,full:true,max:500,placeholder:"Full title of your paper"})}
              ${field("abstract","Abstract",{textarea:true,full:true,max:5000,placeholder:"Paper abstract (optional)"})}
              ${field("keywords","Keywords",{full:true,max:500,placeholder:"Comma-separated keywords (optional)"})}
            </div>
            <h2>Author details</h2>
            <div class="fields">
              ${field("authors","Authors",{required:true,full:true,textarea:true,placeholder:"First author; Second author"})}
              ${field("author_affiliations","Author affiliations",{required:true,textarea:true,full:true})}
              ${field("author_email","Corresponding author email",{required:true,type:"email",max:254,full:true})}
            </div>
          </div>
        </section>
        <section class="step" data-panel="1" hidden>
          <h2>Participant details</h2>
          <div class="fields">
            ${field("name","Full name",{required:true,max:150})}
            ${field("email","Email address",{required:true,type:"email",max:254})}
            ${field("affiliation","Institution or organization",{required:true,full:true})}
            ${field("phone","Phone number",{type:"tel",max:40})}
            ${field("nationality","Country / nationality",{max:100})}
          </div>
  <div class="condition"><h3>Payment information</h3><p id="payment-info" class="muted"></p><a id="payment-link" class="btn secondary small" target="_blank" rel="noopener noreferrer" hidden>Open event payment page ${icon("ArrowUpRight")}</a>
  <div id="payment-fields" hidden><div class="upload-box"><div class="field"><label for="receipt">Payment receipt *</label><input id="receipt" type="file" accept=".png,.jpg,.jpeg,.pdf"><small>PNG, JPEG or PDF up to 8 MB. PDF receipts may have up to five pages.</small></div><div class="actions"><button type="button" class="btn secondary small" id="extract-receipt">${icon("ScanText")} Extract again</button></div><div id="receipt-result" role="status" hidden></div></div><div class="fields">${field("transaction_id","Transaction / UTR ID",{required:true,max:80})}${field("amount","Amount paid",{required:true,max:30,placeholder:"0.00"})}${field("payment_method","Payment method",{max:80,placeholder:"UPI, card, bank transfer"})}${field("payment_date","Payment date",{max:80,placeholder:"YYYY-MM-DD"})}</div></div></div></section>
        <section class="step" data-panel="2" hidden>
          <h2>Review submission</h2>
          <div id="review-summary"></div>
          <label class="check"><input type="checkbox" id="consent" required> I confirm the details are accurate, I have permission to submit the documents, and the organizer may process them for registration.</label>
        </section>
        <div id="form-error" role="alert" hidden></div>
        <div class="form-actions">
          <button id="back" class="btn secondary" type="button" hidden>${icon("ArrowLeft")} Back</button>
          <span id="step-label" class="muted"></span>
          <button class="btn" id="next" type="submit"></button>
        </div>
      </form>
      <aside class="wizard-side" aria-label="Submission overview">
        <section class="conference">
          <span class="availability">${original?"Revision requested":"Registration open"}</span>
          ${conferenceDetails(selected)}
          <img src="/assets/campus.webp" width="2172" height="724" alt="">
        </section>
        <section class="checklist">
          <h2>${icon("ListChecks")} Submission checklist</h2>
          <ul id="requirements"></ul>
        </section>
      </aside>
    </div>`;
  const wizard=new Machine("paper",tables.wizard);
  const stepIndex=()=>({paper:0,participants:1,review:2,submitting:2,uncertain:2,complete:2})[wizard.state];
  const extraction={paper:new Machine(original?.documents.includes("paper")?"selected":"empty",tables.extraction),receipt:new Machine(original?.documents.includes("receipt")?"selected":"empty",tables.extraction)};
  const autoValues={paper:new Map(),receipt:new Map()};
  const owners=new Map();
  const extracting=new Map();
  function stopExtraction(kind){
    const request=extracting.get(kind);
    if(!request)return;
    extracting.delete(kind);
    request.abort();
    extraction[kind].send("INVALIDATE");
    busy($("extract-"+kind),false);
    $("back").disabled=$("next").disabled=extracting.size>0;
  }
  let submissionKey="";
  if(original){for(const [id,value] of Object.entries(original)){const el=$(id);if(el&&el.matches("input:not([type=file]),textarea,select")&&typeof value!=="object")el.value=value??"";}
    $("category").value=original.category;$("category").disabled=true;
    for(const k of original.documents)notice(k+"-result","Previously uploaded document retained unless replaced.","success");
  }
  const hasFile=k=>Boolean($(k).files.length||original?.documents.includes(k));
  const cat=()=>$("category").value;
  const fee=()=>selected.fees[cat()];
  const mode=()=>requirements(cat(),fee());
  const paid=()=>mode().payment!=="not_required";
  const form=$("reg-form");
  if(!original){
    if(draft){
      for(const key of Object.keys(data())){
        if(key!=="event_id"&&key!=="consent"&&typeof draft[key]==="string")$(key).value=draft[key];
      }
    }
    $("save-draft").onclick=()=>{
      try{
        const {consent,...values}=data();
        sessionStorage.setItem(draftKey(selected.id),JSON.stringify(values));
        $("discard").hidden=false;
        toast("Draft saved in this tab without file attachments.");
      }catch{toast("Unable to save this draft. Check browser storage permissions.");}
    };
    $("discard").onclick=()=>{
      if(!confirm("Clear the saved draft and reset this form?"))return;
      clearDraft(selected.id);
      location.reload();
    };
  }
  const paperInput=$("paper");
  const zone=$("paper-zone");
  const emptyLabel=$("upload-label").innerHTML;
  const emptySize=$("upload-size").textContent;
  function fileError(kind,file){
    if(!file)return "";
    if(!file.size)return "This file is empty.";
    if(kind==="paper"?!/\.pdf$/i.test(file.name):!/\.(pdf|jpe?g|png)$/i.test(file.name))return kind==="paper"?"Choose a PDF manuscript.":"Choose a PDF, PNG or JPEG receipt.";
    const limit=kind==="paper"?12:8;
    return file.size>limit*1024*1024?`Choose a file up to ${limit} MB.`:"";
  }
  function renderPaper(){
    const file=paperInput.files[0];
    if(file&&$("restored"))$("restored").hidden=true;
    const retained=!file&&hasFile("paper");
    $("paper-actions").hidden=!file;
    zone.classList.toggle("selected",!!file||retained);
    zone.querySelector(".upload-icon").innerHTML=icon(file||retained?"FileText":"CloudUpload");
    if(file||retained){
      $("upload-label").textContent=file?.name||"Previously submitted manuscript";
      $("upload-size").textContent=(file?Math.max(1,Math.round(file.size/1024))+" KB · ":"")+"Choose a replacement PDF";
    }else{
      $("upload-label").innerHTML=emptyLabel;
      $("upload-size").textContent=emptySize;
    }
  }
  $("remove-paper").onclick=()=>{paperInput.value="";paperInput.dispatchEvent(new Event("change"));paperInput.focus();};
  zone.ondragover=ev=>{ev.preventDefault();zone.classList.add("dragging");};
  zone.ondragleave=()=>zone.classList.remove("dragging");
  zone.ondrop=ev=>{
    ev.preventDefault();zone.classList.remove("dragging");
    const files=ev.dataTransfer.files;
    const error=files.length===1?fileError("paper",files[0]):"Drop a single PDF manuscript.";
    if(error){notice("paper-result",error);return;}
    paperInput.files=files;
    paperInput.dispatchEvent(new Event("change"));
  };
  function checklist(){
    const valid=(...ids)=>ids.every(id=>$(id).value.trim()&&$(id).validity.valid);
    const rows=[["Conference selected",!!selected]];
    if(cat()!=="attendee")rows.push(
      ["Manuscript PDF",hasFile("paper")],
      ["Paper ID and title",valid("paper_id","title")],
      ["Author details",valid("authors","author_affiliations","author_email")]
    );
    rows.push(["Participant details",valid("name","email","affiliation")]);
    if(paid())rows.push(["Payment details",hasFile("receipt")&&valid("amount","transaction_id")&&validAmount()]);
    rows.push(["Final confirmation",$("consent").checked]);
    $("requirements").innerHTML=rows.map(([label,done])=>`<li class="${done?"done":""}"><span aria-label="${done?"Complete":"Incomplete"}" role="img">${done?icon("Check"):""}</span>${label}</li>`).join("");
  }
  function validAmount(){
    const amount=$("amount").value.trim();
    return /^\d{1,8}(\.\d{1,2})?$/.test(amount)&&Number(amount)>=fee()&&Number(amount)>0;
  }
  form.addEventListener("input",checklist);
  renderPaper();
  for(const id of ["title","authors","author_email","author_affiliations","abstract","keywords","transaction_id","amount","payment_method","payment_date"]){
    const owner=new Machine($(id).value?"manual":"empty",tables.ownership);owners.set(id,owner);
    $(id).addEventListener("input",()=>{owner.send($(id).value?"EDIT":"CLEAR");});
  }
  function clearAutofill(kind){
    for(const [id,value] of autoValues[kind])if(owners.get(id)?.state==="automatic"){$(id).value="";owners.get(id).send("CLEAR");}
    autoValues[kind].clear();
  }
  for(const kind of ["paper","receipt"])$(kind).addEventListener("change",()=>{
    const error=fileError(kind,$(kind).files[0]);
    if(error)$(kind).value="";
    stopExtraction(kind);
    if(kind==="receipt")$("extract-receipt").hidden=!$("receipt").files.length;
    extraction[kind].send(hasFile(kind)?"SELECT":"CLEAR");clearAutofill(kind);
    if(kind==="paper"){
      $("paper-extra").hidden=true;
      $("paper-extra").replaceChildren();
      renderPaper();
    }
    notice(kind+"-result",error||(!$(kind).files.length&&hasFile(kind)?"Previously uploaded document retained.":""),error?"error":"success");
    checklist();
    if(!error&&$(kind).files.length)extract(kind);
  });
  const update=()=>{
    const e=selected;
    const attendee=cat()==="attendee";
    $("first-step").textContent=attendee?"Conference":"Paper & authors";
    checklist();
    $("fee-value").textContent=fee()?money(fee(),e.currency):"Free";
    $("paper-group").hidden=mode().paper==="not_required";
    if(attendee&&extracting.has("paper")){
      stopExtraction("paper");
      notice("paper-result","");
    }
    $("payment-fields").hidden=!paid();
    $("receipt").required=paid()&&!original?.documents.includes("receipt");
    $("extract-receipt").hidden=!$("receipt").files.length;
    $("payment-info").textContent=fee()>0?`Pay ${money(fee(),e.currency)} using the organizer's instructions, then upload your receipt.`:"Free registration. No payment is required.";
    const url=safeURL(e.payment_url);$("payment-link").hidden=!(fee()>0&&url);if(url)$("payment-link").href=url;else $("payment-link").removeAttribute("href");
    if(fee()>0&&!url)$("payment-info").textContent+=" Contact the organizer for payment instructions."+ (e.contact?" "+e.contact:"");
  };
  $("category").addEventListener("change",update);
  function data(){
    const values={event_id:selected.id};for(const name of ["category","name","email","affiliation","phone","nationality","paper_id","title","authors","author_email","author_affiliations","abstract","keywords","transaction_id","amount","payment_method","payment_date"])values[name]=$(name).value.trim();
    if(cat()==="attendee")for(const name of ["paper_id","title","authors","author_email","author_affiliations","abstract","keywords"])values[name]="";
    if(!paid())for(const name of ["transaction_id","amount","payment_method","payment_date"])values[name]="";
    values.consent=$("consent").checked;return values;
  }
  function show(){
    const step=stepIndex();document.querySelectorAll("[data-panel]").forEach(el=>el.hidden=Number(el.dataset.panel)!==step);
    document.querySelectorAll("[data-step]").forEach((el,i)=>{
      el.classList.toggle("completed",i<step);
      el.querySelector(".step-number").innerHTML=i<step?icon("Check"):String(i+1);
      if(i===step)el.setAttribute("aria-current","step");else el.removeAttribute("aria-current");});
    $("back").hidden=step===0;$("next").innerHTML=step===2?(original?"Resubmit":"Submit registration")+" "+icon("Send"):"Continue "+icon("ArrowRight");$("step-label").textContent=`Step ${step+1} of 3`;notice("form-error","");
    if(step===2){const d=data();const pairs=[["Event",selected.name],["Category",categories[d.category]],["Participant",d.name],["Email",d.email],["Affiliation",d.affiliation],["Phone",d.phone],["Country",d.nationality],["Fee",money(fee(),selected.currency)]];
      if(cat()!=="attendee")pairs.push(["Paper ID",d.paper_id],["Title",d.title],["Authors",d.authors],["Corresponding email",d.author_email],["Author affiliations",d.author_affiliations],["Abstract",d.abstract],["Keywords",d.keywords],["Paper file",$("paper").files[0]?.name||(hasFile("paper")?"Previously uploaded PDF":"")]);
      if(paid())pairs.push(["Transaction ID",d.transaction_id],["Payment method",d.payment_method],["Payment date",d.payment_date],["Reported amount",d.amount+" "+selected.currency],["Receipt",$("receipt").files[0]?.name||(hasFile("receipt")?"Previously uploaded receipt":"")]);$("review-summary").innerHTML=summary(pairs);}
  }
  function validate(){
    const step=stepIndex();
    if(step===1&&paid()&&!hasFile("receipt")){
      notice("receipt-result","A payment receipt is required for this registration.");
      $("receipt").focus();return false;
    }
    if(step===0&&cat()!=="attendee"&&!hasFile("paper")){notice("paper-result","Upload your accepted paper PDF.");paperInput.focus();return false;}
    const fields=document.querySelector(`[data-panel="${step}"]`).querySelectorAll("input,select,textarea");
    for(const control of fields){
      if(control.closest("[hidden]"))continue;
      if(control.required&&control.type!=="checkbox")control.value=control.value.trim();
      if(!control.checkValidity()){control.reportValidity();return false;}
    }
    if(step===1&&paid()&&!/^[A-Za-z0-9][A-Za-z0-9/._-]{5,79}$/.test($("transaction_id").value.trim())){
      notice("receipt-result","Enter a valid transaction or UTR ID of at least six characters.");
      $("transaction_id").focus();return false;
    }
    if(step===1&&paid()&&!validAmount()){notice("form-error","Enter a positive payment amount at least equal to the registration fee.");$("amount").focus();return false;}
    return true;
  }
  function moveToStep(){
    show();
    const progress=document.querySelector(".step-list");
    progress.focus({preventScroll:true});
    progress.scrollIntoView({block:"start"});
  }
  $("back").addEventListener("click",()=>{
    if(extracting.size||!wizard.send("BACK"))return;
    $("consent").checked=false;
    checklist();
    moveToStep();
  });
  $("reg-form").addEventListener("submit",async ev=>{
    ev.preventDefault();if(extracting.size){notice("form-error","Wait for document extraction to finish.");return;}if(!validate())return;
    if(stepIndex()<2){if(!wizard.send("NEXT"))return;moveToStep();return;}
    const wasUncertain=wizard.state==="uncertain";
    if(!wizard.send(wasUncertain?"RETRY":"SUBMIT"))return;
    for(const b of document.querySelectorAll(".draft-actions button"))b.disabled=true;
    const button=$("next");busy(button,true,"Submitting…");$("back").disabled=true;$("consent").disabled=true;notice("form-error","");
    try{const fd=new FormData();fd.append("payload",JSON.stringify(data()));if(cat()!=="attendee"&&$("paper").files[0])fd.append("paper",$("paper").files[0]);if(paid()&&$("receipt").files[0])fd.append("receipt",$("receipt").files[0]);
      if(original){fd.append("ident",original.id);fd.append("tracking_code",correction.token);fd.append("version",original.version);
        await api("/api/corrections",{method:"POST",body:fd});wizard.send("SUCCESS");main.innerHTML=heading("Corrections submitted","Your updated registration is ready for organizer review.")+'<a class="btn" href="/status">Track registration</a>';return;}
      submissionKey=submissionKey||newKey();storeKey(submissionKey,selected.id);fd.append("submission_key",submissionKey);fd.append("event_version",selected.version);
      const result=await api("/api/submissions",{method:"POST",body:fd});wizard.send("SUCCESS");received(result);
    }catch(e){
      if(original||(!wasUncertain&&e.status&&e.status<500)){wizard.send("FAIL");for(const b of document.querySelectorAll(".draft-actions button"))b.disabled=false;if(!original){storeKey("");submissionKey="";}notice("form-error",original&&!e.status?"Correction outcome is uncertain. Check the registration status before retrying.":e.message);$("back").disabled=false;$("consent").disabled=false;busy(button,false);}
      else{wizard.send("UNCERTAIN");notice("form-error","Submission outcome is uncertain. Retry with the same details, or refresh to recover the previous registration. Do not start a new registration yet.","warning");busy(button,false);$("back").disabled=true;}
    }
  });
  async function extract(kind){
    const file=$(kind).files[0];const button=$("extract-"+kind);if(!file){notice(kind+"-result","Choose a file first.","warning");return;}
    if(file.size>(kind==="paper"?12:8)*1024*1024){notice(kind+"-result","File is too large.");return;}
    if(!extraction[kind].send("START"))return;
    const request=new AbortController();
    extracting.set(kind,request);
    $("back").disabled=$("next").disabled=true;
    busy(button,true,"Extracting…");
    notice(kind+"-result",kind==="paper"?"Reading paper and author details…":"Reading payment details…","");
    try{
      const fd=new FormData();fd.append("file",file);
      const result=await api("/api/extract/"+kind,{method:"POST",body:fd,signal:request.signal});
      if(request.signal.aborted||$(kind).files[0]!==file)return;
      if(kind==="paper"){
        const extra=[];
        if(result.publication_date)extra.push(["Publication date",result.publication_date]);
        if(result.emails?.length>1)extra.push(["Author emails",result.emails.join(", ")]);
        $("paper-extra").innerHTML=extra.length?summary(extra):"";
        $("paper-extra").hidden=!extra.length;
      }
      const fields=kind==="paper"?{title:result.title,authors:result.authors?.join("; "),author_email:result.emails?.[0],author_affiliations:result.affiliations?.join("; "),abstract:result.abstract,keywords:result.keywords?.join(", ")}:{transaction_id:result.transaction_id,amount:result.amount,payment_method:result.payment_method,payment_date:result.date};
      clearAutofill(kind);
      for(const [id,value] of Object.entries(fields))if(value&&!$(id).value&&owners.get(id)?.send("AUTO")){$(id).value=value;autoValues[kind].set(id,$(id).value);}
      const warnings=extractionWarnings(result);
      if(kind==="receipt"&&result.currency&&result.currency!==selected.currency)warnings.push("Detected receipt currency differs from the event currency.");
      extraction[kind].send(warnings.length?"PARTIAL":"SUCCESS");
      notice(kind+"-result",warnings.join(" "),"warning");
    }catch(e){
      if(request.signal.aborted)return;
      extraction[kind].send("FAIL");
      notice(kind+"-result",e.message+" You can enter the details manually.","warning");
    }finally{
      if(extracting.get(kind)===request){
        extracting.delete(kind);
        $("back").disabled=$("next").disabled=extracting.size>0;
        busy(button,false);
        checklist();
      }
    }
  }
  $("extract-paper").onclick=()=>extract("paper");$("extract-receipt").onclick=()=>extract("receipt");update();show();
}
async function status(){
  main.innerHTML=`<div class="tracking">${heading("Track submission","")}<form id="track-form" class="panel"><div class="fields">${field("track-id","Registration ID",{required:true,full:true,placeholder:"REG-…",max:80})}${field("track-code","Private tracking code",{required:true,full:true,max:100})}</div><div id="track-error" role="alert" hidden></div><div class="form-actions"><a href="/" class="btn secondary">Back to events</a><button class="btn" id="lookup" type="submit">${icon("Search")} Check status</button></div></form><div id="track-result" class="panel" hidden></div></div>`;
  const task=new LatestTask(),correctionTask=new LatestTask();
  $("track-form").onsubmit=async e=>{e.preventDefault();const req=task.begin();const credentials={id:$("track-id").value.trim(),tracking_code:$("track-code").value.trim()};busy($("lookup"),true,"Checking…");notice("track-error","");$("track-result").hidden=true;try{const r=await api("/api/status",{...json("POST",credentials),signal:req.signal});if(!task.finish(req.id,true))return;$("track-result").innerHTML=`<h2>${esc(r.event_name)}</h2>${badge(r.status)}${summary([["Registration ID",r.id],["Submitted",date(r.created)],["Updated",date(r.updated)],["Payment",paymentLabels[r.payment_status]],["Organizer note",r.review_note||"No review note yet."]])}${r.can_correct?'<button class="btn" id="correct-registration">'+icon("FilePenLine")+' Submit requested corrections</button>':""}`;$("track-result").hidden=false;if($("correct-registration"))$("correct-registration").onclick=async()=>{const button=$("correct-registration"),request=correctionTask.begin();busy(button,true,"Loading…");try{const record=await api("/api/corrections/details",{...json("POST",credentials),signal:request.signal});if(correctionTask.finish(request.id,true)&&button.isConnected)await registration({record,token:credentials.tracking_code});}catch(e){if(correctionTask.finish(request.id,false)&&button.isConnected){notice("track-error",e.message);busy(button,false);}}};}catch(e){if(task.finish(req.id,false))notice("track-error",e.message);}finally{if(req.id===task.serial&&$("lookup"))busy($("lookup"),false);}};
  for(const id of ["track-id","track-code"])$(id).addEventListener("input",()=>{task.cancel();correctionTask.cancel();$("track-result").hidden=true;notice("track-error","");if($("lookup").disabled)busy($("lookup"),false);});
}
async function admin(){
  try{await api("/api/admin/session");authState.send("AUTHENTICATED");await dashboard();}
  catch(e){if(authState.state==="checking")authState.send(e.status===401?"ANONYMOUS":"FAIL");login(e.status===401?"":e.message);}
}
function login(msg=""){
  if(authState.state==="authenticated")authState.send("EXPIRE");
  adminDispose();
  main.innerHTML=`<div class="narrow">${heading("Organizer sign in","")}<form class="panel" id="login-form"><div class="field"><label for="password">Organizer password</label><input id="password" type="password" autocomplete="current-password" required></div><div id="login-error" role="alert" hidden></div><div class="form-actions"><a class="btn secondary" href="/">Back to events</a><button class="btn" id="login-button" type="submit">${icon("LogIn")} Sign in</button></div></form></div>`;
  notice("login-error",msg);
  $("login-form").onsubmit=async e=>{
    e.preventDefault();if(authState.state==="unavailable"){authState.send("RETRY");authState.send("ANONYMOUS");}if(!authState.send("LOGIN"))return;
    const button=$("login-button");busy(button,true,"Signing in…");
    try{await api("/api/admin/login",json("POST",{password:$("password").value}));authState.send("AUTHENTICATED");await dashboard();}
    catch(e){authState.send("FAIL");if(button.isConnected){notice("login-error",e.message);busy(button,false);}}
  };
}
function confirmDiscard(editor){return editor?.state!=="saving"&&(editor?.state!=="dirty"||confirm("Discard unsaved changes?"));}
async function dashboard(){
  const tab=new Machine("subs",tables.tabs), task=new LatestTask();
  let active=true,view={dispose:()=>{},canLeave:()=>true};
  adminDispose=()=>{active=false;task.cancel();view.dispose();};
  main.innerHTML=heading("Organizer dashboard","",'<button class="btn secondary" id="logout">'+icon("LogOut")+' Sign out</button>')+
    `<div class="tabs"><button class="tab active" id="sub-tab">Registrations</button><button class="tab" id="event-tab">Events &amp; fees</button></div><div id="admin-content"></div>`;
  $("logout").onclick=async()=>{
    if(!view.canLeave()||!authState.send("LOGOUT"))return;const b=$("logout");busy(b,true,"Signing out…");
    try{await api("/api/admin/logout",{method:"POST"});authState.send("SUCCESS");login();}
    catch(e){authState.send("FAIL");if(active){toast(e.message);busy(b,false);}}
  };
  async function switchTab(which,force=false){
    if(!active||(!force&&!view.canLeave()))return;
    view.dispose();view={dispose:()=>{},canLeave:()=>true};tab.send(which==="subs"?"SUBS":"EVENTS");
    $("sub-tab").classList.toggle("active",tab.state==="subs");$("event-tab").classList.toggle("active",tab.state==="events");
    $("admin-content").innerHTML='<p role="status" class="muted">Loading organizer workspace…</p>';
    const req=task.begin();try{const events=await api("/api/admin/events",{signal:req.signal});if(!active||!task.finish(req.id,true))return;view=tab.state==="subs"?registrations(events):eventManager(events,()=>switchTab("events",true));}
    catch(e){if(active&&task.finish(req.id,false))$("admin-content").innerHTML=`<div class="notice error">${esc(e.message)}</div><button class="btn secondary" id="reload-admin">Retry</button>`, $("reload-admin").onclick=()=>switchTab(which,true);}
  }
  $("sub-tab").onclick=()=>switchTab("subs");$("event-tab").onclick=()=>switchTab("events");await switchTab("subs",true);
}
function registrations(events){
  $("admin-content").innerHTML=`<section class="panel"><form class="toolbar" id="filters"><input id="search" aria-label="Search registrations" placeholder="Search name, email, title or ID"><select id="event-filter" aria-label="Filter event"><option value="">All events</option>${events.map(e=>`<option value="${esc(e.id)}">${esc(e.name)}</option>`).join("")}</select><select id="state-filter" aria-label="Filter status"><option value="">All statuses</option>${Object.entries(states).map(([k,v])=>`<option value="${k}">${v}</option>`).join("")}</select><button type="submit" class="btn secondary">${icon("Search")} Apply filters</button></form><div class="section-heading"><h2>Registrations <span id="count" class="muted"></span></h2><a class="btn secondary small" id="export" href="/api/admin/export">${icon("Download")} Export CSV</a></div><div id="list-error" role="alert" hidden></div><div id="table" class="table-wrap"></div><div class="pagination"><span id="range"></span><div class="actions"><button id="prev" class="btn secondary small">${icon("ArrowLeft")} Previous</button><button id="more" class="btn secondary small">Next ${icon("ArrowRight")}</button></div></div></section><div id="detail" class="event-edit" hidden></div>`;
  const list=new LatestTask(), detailTask=new LatestTask();let active=true,offset=0,limit=20,total=0,editor=null,selected=null,exporting=false;
  const canLeave=()=>!exporting&&confirmDiscard(editor);
  const params=()=>new URLSearchParams({event_id:$("event-filter").value,status:$("state-filter").value,search:$("search").value});
  let applied=params();
  async function load(){
    const req=list.begin(),q=new URLSearchParams(applied),page=offset;
    notice("list-error","");$("prev").disabled=$("more").disabled=true;$("range").textContent="Loading…";$("export").href="/api/admin/export?"+q;q.set("limit",limit);q.set("offset",page);
    try{const r=await api("/api/admin/submissions?"+q,{signal:req.signal});if(!active||!list.finish(req.id,true))return;total=r.total;
      if(page>=total&&page>0){offset=Math.max(0,Math.floor((total-1)/limit)*limit);load();return;}
      $("count").textContent=`(${total})`;$("range").textContent=total?`${page+1}–${Math.min(page+limit,total)} of ${total}`:"0 registrations";$("prev").disabled=page===0;$("more").disabled=page+limit>=total;
      $("table").innerHTML=r.items.length?`<table class="table"><thead><tr><th>ID / date</th><th>Participant</th><th>Event</th><th>Category</th><th>Status</th><th>Payment</th><th>Action</th></tr></thead><tbody>${r.items.map(x=>`<tr><td>${esc(x.id)}<small>${esc(date(x.created))}</small></td><td>${esc(x.name)}<small>${esc(x.email)}</small></td><td>${esc(x.event_name)}</td><td>${esc(categories[x.category])}</td><td>${badge(x.status)}</td><td>${esc(paymentLabels[x.payment_status])}</td><td><button class="btn secondary small review-button" data-id="${esc(x.id)}">Review</button></td></tr>`).join("")}</tbody></table>`:'<div class="empty">No registrations match these filters.</div>';
      document.querySelectorAll(".review-button").forEach(b=>b.onclick=()=>openDetail(b.dataset.id));
    }catch(e){if(active&&list.finish(req.id,false)){notice("list-error",e.message);$("range").textContent="Load failed. Apply filters to retry.";}}
  }
  async function openDetail(id,force=false){
    if(!active||(!force&&!canLeave()))return;
    editor=null;selected=id;const container=$("detail"),req=detailTask.begin();container.hidden=false;container.innerHTML='<p role="status" class="muted">Loading registration…</p>';
    try{const [r,cloud]=await Promise.all([api("/api/admin/submissions/"+encodeURIComponent(id),{signal:req.signal}),api("/api/admin/cloud",{signal:req.signal})]);if(!active||selected!==id||!detailTask.finish(req.id,true))return;
      editor=new Machine("closed",tables.editor);editor.send("OPEN");const currentEditor=editor;
      const pairs=[["Event",r.event_name],["Category",categories[r.category]],["Name",r.name],["Email",r.email],["Affiliation",r.affiliation],["Phone",r.phone],["Nationality",r.nationality],["Paper ID",r.paper_id],["Title",r.title],["Authors",r.authors],["Author email",r.author_email],["Affiliations",r.author_affiliations],["Abstract",r.abstract],["Keywords",r.keywords],["Transaction ID",r.transaction_id],["Reported amount",r.amount?r.amount+" "+r.currency:"—"],["Expected amount",money(r.expected_amount,r.currency)],["Payment method",r.payment_method],["Payment date",r.payment_date],["Revision",r.version]];
      const reviewOptions=r.allowed_review_statuses.filter(s=>s!=="approved"||!r.expected_amount||r.payment_status==="verified");
      const history=(items,labels)=>items.map(h=>`<div class="history-item"><span class="badge">${esc(labels[h.status]||h.status)}</span><small>${esc(date(h.created))}</small><p>${esc(h.note||"No note")}</p></div>`).join("");
      const paymentForm=r.allowed_payment_statuses.length?`<form id="payment-form"><div class="field"><label for="payment-decision">Payment decision</label><select id="payment-decision">${r.allowed_payment_statuses.map(k=>`<option value="${k}">${esc(paymentLabels[k])}</option>`).join("")}</select></div><div class="field"><label for="payment-note">Verification reason (internal)</label><textarea id="payment-note" required maxlength="2000" placeholder="Reconciled with official bank records…"></textarea></div><button class="btn" type="submit" id="save-payment">Save payment decision</button></form>`:"";
      container.innerHTML=`<div class="section-heading"><h2>${esc(r.id)} ${badge(r.status)}</h2><button class="btn secondary small" id="close-detail">Close</button></div><div class="detail-grid"><div class="panel"><h3>Registration information</h3>${summary(pairs)}<div class="actions">${r.documents.map(k=>`<a class="btn secondary small" href="/api/admin/submissions/${encodeURIComponent(id)}/documents/${k}">${icon("Download")} Download ${esc(k)}</a>`).join("")}</div><hr><h3>Google export</h3>${summary([["Status",exportLabels[r.export.state]],["Phase",r.export.phase],["Exported revision",r.export.exported_version],["Last updated",date(r.export.updated)]])}${r.export.error?`<div class="notice warning">${esc(r.export.error)}</div>`:""}${cloud.configured?`<button class="btn secondary small" id="sync-google" ${r.export.state==="exporting"?"disabled":""}>${icon("Upload")} Export to Google Drive &amp; Sheets</button><button class="btn ghost small" id="refresh-detail">Refresh status</button>`:'<p class="muted">Google export is not configured.</p>'}<div id="cloud-result" role="status" hidden></div></div><div><div class="panel"><h3>Payment verification</h3><p><span class="badge ${r.payment_status==="verified"?"approved":""}">${esc(paymentLabels[r.payment_status])}</span></p><p class="muted">Verify against official payment records, not OCR text.</p>${paymentForm}<div id="payment-error" role="alert" hidden></div>${history(r.payment_history,paymentLabels)}</div><form class="panel event-edit" id="review-form"><h3>Review decision</h3>${r.expected_amount>0&&r.payment_status!=="verified"?'<p class="notice warning">A paid registration cannot be approved until payment is verified.</p>':""}<div class="field"><label for="review-action">Action</label><select id="review-action">${reviewOptions.length?'<option value="decide">Make decision</option>':""}${r.can_reopen?'<option value="reopen">Reopen for review</option>':""}<option value="note">Update participant note</option></select></div><div class="field"><label for="review-state">Status</label><select id="review-state"></select></div><div class="field"><label for="review-note">Note visible to participant</label><textarea id="review-note" maxlength="2000"></textarea></div><div id="review-error" role="alert" hidden></div><button id="save-review" class="btn" type="submit">Save decision</button></form><div class="panel event-edit"><h3>Review history</h3>${history(r.history,states)}</div></div></div>`;
      function updateReview(){const action=$("review-action").value;const opts=action==="reopen"?["pending"]:action==="note"?[r.status]:reviewOptions;$("review-state").innerHTML=opts.map(k=>`<option value="${k}">${esc(states[k])}</option>`).join("");}
      updateReview();$("review-action").onchange=updateReview;
      const forms=[ $("review-form"),$("payment-form") ].filter(Boolean),dirtyForms=new Set();forms.forEach(f=>f.addEventListener("input",()=>{dirtyForms.add(f.id);currentEditor.send("DIRTY");}));
      const alive=()=>active&&selected===id&&editor===currentEditor&&container.isConnected;
      async function save(url,body,button,error){if([...dirtyForms].some(id=>id!==button.form.id)&&!confirm("Saving this decision reloads the other form. Discard its unsaved edits?"))return;if(!currentEditor.send("SAVE"))return;busy(button,true,"Saving…");forms.forEach(f=>f.querySelectorAll("input,textarea,select,button").forEach(el=>el.disabled=true));try{await api(url,json("PATCH",body));if(!alive())return;currentEditor.send("SUCCESS");toast("Decision saved.");load();await openDetail(id,true);}catch(e){if(!alive())return;currentEditor.send("FAIL");notice(error,e.message);forms.forEach(f=>f.querySelectorAll("input,textarea,select,button").forEach(el=>el.disabled=false));busy(button,false);}}
      $("review-form").onsubmit=e=>{e.preventDefault();save("/api/admin/submissions/"+encodeURIComponent(id),{version:r.version,action:$("review-action").value,status:$("review-state").value,note:$("review-note").value.trim()},$("save-review"),"review-error");};
      if($("payment-form"))$("payment-form").onsubmit=e=>{e.preventDefault();save("/api/admin/submissions/"+encodeURIComponent(id)+"/payment",{version:r.version,status:$("payment-decision").value,note:$("payment-note").value.trim()},$("save-payment"),"payment-error");};
      if($("sync-google"))$("sync-google").onclick=async()=>{if(exporting||!confirmDiscard(currentEditor))return;exporting=true;const b=$("sync-google");busy(b,true,"Exporting…");forms.forEach(f=>f.querySelectorAll("input,textarea,select,button").forEach(el=>el.disabled=true));try{await api("/api/admin/submissions/"+encodeURIComponent(id)+"/export-google",{method:"POST"});if(alive())toast("Cloud export completed.");}catch(e){if(alive())toast(e.message);}finally{exporting=false;if(alive())await openDetail(id,true);}};
      if($("refresh-detail"))$("refresh-detail").onclick=()=>openDetail(id);$("close-detail").onclick=()=>{if(!canLeave())return;detailTask.cancel();selected=null;editor=null;container.hidden=true;};container.scrollIntoView({behavior:"smooth",block:"start"});
    }catch(e){if(active&&selected===id&&detailTask.finish(req.id,false))container.innerHTML=`<div class="notice error">${esc(e.message)}</div><button class="btn secondary" id="close-error-detail">Close</button>`, $("close-error-detail").onclick=()=>{container.hidden=true;selected=null;};}
  }
  $("filters").onsubmit=e=>{e.preventDefault();applied=params();offset=0;load();};$("prev").onclick=()=>{offset=Math.max(0,offset-limit);load();};$("more").onclick=()=>{if(offset+limit<total){offset+=limit;load();}};load();
  return {dispose:()=>{active=false;list.cancel();detailTask.cancel();},canLeave};
}
function eventManager(events,refresh){
  let active=true,editorState=null;
  const canLeave=()=>confirmDiscard(editorState);
  $("admin-content").innerHTML=`<div class="section-heading"><h2>Events</h2><button class="btn" id="new-event">${icon("Plus")} Create event</button></div><div class="grid">${events.map(e=>`<div class="card"><div class="event-top"><h3>${esc(e.name)}</h3><span class="badge ${e.open?"open":""}">${esc(eventLabels[e.status])}</span></div><p class="muted">${esc(e.description)}</p><small>${esc(e.date||"No date set")} · ${esc(e.currency)} · Revision ${e.version}</small><p>${Object.entries(e.fees).map(([k,v])=>`${esc(categories[k])}: ${esc(money(v,e.currency))}`).join("<br>")}</p>${e.status!=="archived"?`<button class="btn secondary small edit-event" data-id="${esc(e.id)}">${icon("Pencil")} Edit settings</button>`:""}</div>`).join("")}</div><div id="event-editor" class="panel event-edit" hidden></div>`;
  function editEvent(event){
    if(!active||!canLeave())return;
    const e=event||{name:"",description:"",date:"",venue:"",contact:"",currency:"INR",payment_url:"",status:"draft",allowed_statuses:["open","closed"],fees:{student:0,academic:0,industry:0,attendee:0}};
    editorState=new Machine("closed",tables.editor);editorState.send("OPEN");const current=editorState;
    const editor=$("event-editor");editor.hidden=false;editor.innerHTML=`<h2>${event?"Edit event":"Create event"}</h2><form id="event-form"><div class="fields">${field("event-name","Event name",{required:true,value:e.name,max:120})}${field("event-date","Event date or range",{value:e.date,max:100})}${field("event-venue","Venue",{value:e.venue,max:180})}${field("event-contact","Organizer contact",{value:e.contact,max:180})}${field("event-description-edit","Description",{full:true,textarea:true,value:e.description})}${field("event-payment-url","Payment instructions URL (HTTPS)",{full:true,value:e.payment_url,max:1000,type:"url"})}<div class="field full"><label for="accepted-papers">Accepted paper IDs (one per line)</label><textarea id="accepted-papers" placeholder="PAPER-001" maxlength="1000000">${esc((e.accepted_paper_ids||[]).join("\n"))}</textarea><small>Optional acceptance list from your paper submission system.</small></div><div class="field"><label for="currency">Currency</label><select id="currency">${["INR","USD","EUR","GBP"].map(c=>`<option ${c===e.currency?"selected":""}>${c}</option>`).join("")}</select></div><div class="field"><label for="event-status">Event lifecycle</label><select id="event-status">${[e.status,...e.allowed_statuses].map(k=>`<option value="${k}">${esc(eventLabels[k])}</option>`).join("")}</select><small>Only valid transitions are offered. Archived events cannot be edited.</small></div>${Object.entries(categories).map(([k,v])=>`<div class="field"><label for="fee-${k}">${esc(v)} fee</label><input type="number" min="0" max="1000000" step=".01" required id="fee-${k}" value="${esc(e.fees[k])}"></div>`).join("")}</div><div id="event-error" role="alert" hidden></div><div class="form-actions"><button class="btn secondary" type="button" id="cancel-event">Cancel</button><button class="btn" id="save-event" type="submit">${icon("Save")} Save event</button></div></form>`;
    editor.scrollIntoView({behavior:"smooth"});$("event-form").addEventListener("input",()=>current.send("DIRTY"));$("cancel-event").onclick=()=>{if(!canLeave())return;current.send("CLOSE");editor.hidden=true;};
    $("event-form").onsubmit=async ev=>{ev.preventDefault();if(!current.send("SAVE"))return;const data={name:$("event-name").value,description:$("event-description-edit").value,date:$("event-date").value,venue:$("event-venue").value,contact:$("event-contact").value,currency:$("currency").value,payment_url:$("event-payment-url").value,accepted_paper_ids:$("accepted-papers").value.split(/\r?\n/).map(x=>x.trim()).filter(Boolean),status:$("event-status").value,fees:Object.fromEntries(Object.keys(categories).map(k=>[k,Number($("fee-"+k).value)])),...(event?{version:event.version}:{})};const b=$("save-event");busy(b,true,"Saving…");$("event-form").querySelectorAll("input,textarea,select,button").forEach(el=>el.disabled=true);try{await api("/api/admin/events"+(event?"/"+encodeURIComponent(event.id):""),json(event?"PUT":"POST",data));if(active&&editorState===current){current.send("SUCCESS");toast("Event saved.");refresh();}}catch(err){if(active&&editorState===current){current.send("FAIL");notice("event-error",err.message);$("event-form").querySelectorAll("input,textarea,select,button").forEach(el=>el.disabled=false);busy(b,false);}}};
  }
  $("new-event").onclick=()=>editEvent();document.querySelectorAll(".edit-event").forEach(b=>b.onclick=()=>editEvent(events.find(e=>e.id===b.dataset.id)));
  return {dispose:()=>{active=false;},canLeave};
}
(async()=>{const req=appTask.begin();try{const h=await healthRequest;if(h&&h.workflow_version!==2&&path!=="/events"){main.innerHTML=heading("Server restart required","The frontend has been updated, but the running server is using the previous workflow API. Restart Paperdesk in its original terminal, then reload this page.");appTask.finish(req.id,false);return;}if(path==="/tools")await documentTools();else if(path==="/registration")await registration();else if(path==="/status")await status();else if(path==="/admin")await admin();else await eventsPage();appTask.finish(req.id,true);}catch(e){appTask.finish(req.id,false);main.innerHTML=heading("Something went wrong",esc(e.message))+'<a class="btn" href="/">Return to events</a>';}})();
