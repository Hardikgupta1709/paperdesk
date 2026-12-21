/* Shared explicit state machines. Pure policies are testable without a DOM. */
(function(root){
  'use strict';
  class Machine {
    constructor(initial, transitions, onChange=()=>{}) {this.state=initial;this.transitions=transitions;this.onChange=onChange;}
    can(event){return Object.hasOwn(this.transitions[this.state]||{},event);}
    send(event){if(!this.can(event))return false;this.state=this.transitions[this.state][event];this.onChange(this.state,event);return true;}
  }
  const tables={
    wizard:{paper:{NEXT:'participants'},participants:{NEXT:'review',BACK:'paper'},review:{BACK:'participants',SUBMIT:'submitting'},submitting:{SUCCESS:'complete',FAIL:'review',UNCERTAIN:'uncertain'},uncertain:{RETRY:'submitting',RECOVER:'complete',ABSENT:'review'},complete:{}},
    extraction:{empty:{SELECT:'selected',START:'processing'},selected:{CLEAR:'empty',SELECT:'selected',START:'processing'},processing:{SUCCESS:'result',PARTIAL:'partial',FAIL:'failed',INVALIDATE:'stale'},result:{CLEAR:'empty',SELECT:'selected',START:'processing'},partial:{CLEAR:'empty',SELECT:'selected',START:'processing'},failed:{CLEAR:'empty',SELECT:'selected',START:'processing'},stale:{CLEAR:'empty',SELECT:'selected',START:'processing'}},
    task:{idle:{START:'loading'},loading:{START:'loading',SUCCESS:'ready',FAIL:'error',CANCEL:'idle'},ready:{START:'loading',RESET:'idle'},error:{START:'loading',RESET:'idle'}},
    editor:{closed:{OPEN:'editing'},editing:{DIRTY:'dirty',SAVE:'saving',CLOSE:'closed'},dirty:{DIRTY:'dirty',SAVE:'saving',CLOSE:'closed'},saving:{SUCCESS:'saved',FAIL:'dirty'},saved:{CLOSE:'closed',OPEN:'editing'}},
    auth:{checking:{AUTHENTICATED:'authenticated',ANONYMOUS:'anonymous',FAIL:'unavailable'},anonymous:{LOGIN:'authenticating'},authenticating:{AUTHENTICATED:'authenticated',FAIL:'anonymous'},authenticated:{LOGOUT:'logging_out',EXPIRE:'anonymous'},logging_out:{SUCCESS:'anonymous',FAIL:'authenticated',EXPIRE:'anonymous'},unavailable:{RETRY:'checking'}},
    tabs:{subs:{EVENTS:'events'},events:{SUBS:'subs'}},
    mode:{paper:{RECEIPT:'receipt'},receipt:{PAPER:'paper'}},
    notification:{hidden:{SHOW:'visible'},visible:{SHOW:'visible',HIDE:'hidden'}},
    health:{checking:{UP:'online',DOWN:'offline'},online:{CHECK:'checking'},offline:{CHECK:'checking'}},
    ownership:{empty:{AUTO:'automatic',EDIT:'manual'},automatic:{EDIT:'manual',CLEAR:'empty',AUTO:'automatic'},manual:{EDIT:'manual',CLEAR:'empty'}}
  };
  class LatestTask {
    constructor(){this.machine=new Machine('idle',tables.task);this.serial=0;this.controller=null;}
    begin(){this.controller?.abort();this.controller=new AbortController();const id=++this.serial;this.machine.send('START');return {id,signal:this.controller.signal};}
    current(id){return id===this.serial&&this.machine.state==='loading';}
    finish(id,ok){if(!this.current(id))return false;return this.machine.send(ok?'SUCCESS':'FAIL');}
    cancel(){this.controller?.abort();this.serial++;if(!this.machine.send('CANCEL'))this.machine.send('RESET');}
  }
  function requirements(category,fee){return {paper:category==='attendee'?'not_required':'required',payment:Number(fee)>0?'required':'not_required'};}
  function publicRoute(pathname,query){
    if(pathname==="/")return "/events";
    if(pathname!=="/registration")return pathname;
    if(query.get("view")==="tools")return "/tools";
    return query.get("event")?.trim()?"/registration":"/events";
  }
  function selectedConference(events,id){
    return events.find(event=>event.open && event.id===id);
  }
  function filterEvents(events,search,status){
    const text=search.trim().toLowerCase();
    return events.filter(event=>(status==="all"||event.open===(status==="open")) &&
      [event.name,event.venue,event.description].some(field=>String(field||"").toLowerCase().includes(text)));
  }
  const api={Machine,tables,LatestTask,requirements,publicRoute,selectedConference,filterEvents};
  if(typeof module!=='undefined'&&module.exports)module.exports=api;else root.PaperdeskWorkflow=api;
})(typeof globalThis!=='undefined'?globalThis:this);
