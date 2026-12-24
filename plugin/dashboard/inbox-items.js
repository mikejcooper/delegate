/* Items: every item Delegate has seen, run or not, worked out from the traces and the done list. One copy, read by the
   Inbox page (workflows.html) and by the top bar's Inbox button and drop-down on every page (topbar.js), so the number
   on the button is always the one the page shows. Needs runpath.js first.
   InboxItems.set(board, workflows, watcher status), then InboxItems.build() -> {items, reqs}. It never changes them. */
window.InboxItems=(function(){
var B=null,W=null,WS=null;
function set(b,w,ws){B=b;W=w;WS=ws}
function ts(v){if(typeof v==="number")return v;var d=new Date(v);return isNaN(d)?0:d/1000}
function wfOf(run){return RunPath.classify(run,W)}
function routeOf(run){if(!W||!run||!B)return"";var o=RunPath.ofRun(run,W,B.runs);return!o.done||!o.hasPaths?"":o.path||"Not one of the paths"}
function catPath(k){var out=[],seen={},C=(W&&W.categories)||{};while(k&&C[k]&&!seen[k]){seen[k]=1;out.unshift(C[k]);k=C[k].parent}return out}
function wfNames(def,skill){ /* -> {name:"Security · Alert", path:"Check B · Mac sign-in", area:"Security"} */
  if(!def&&W&&skill)def=W.workflows.filter(function(w){return w.skill===skill})[0];
  if(!def)return{name:skill?skill.replace(/^workflow-/,"").replace(/-/g," "):"Unknown agent",path:"",area:""};
  var p=catPath(def.category);
  if(p.length>1)return{name:p.map(function(c){return c.name}).join(" · "),path:def.short||"",area:p[0].name};
  return{name:(p[0]?p[0].name+" · ":"")+(def.short||def.name),path:"",area:p[0]?p[0].name:""}}
function entryLabel(id){var e=((B&&B.entries)||[]).filter(function(x){return x.id===id})[0];return e?e.label:id?id:""}
/* the workflow a trigger starts, by its own short name (a trigger lives inside its workflow) */
function wfOfEntry(e){var w=W&&(W.workflows||[]).filter(function(x){return(x.entries||[]).indexOf(e.id)>=0||(!!e.workflow&&(x.match||{}).skill===e.workflow)})[0];return w||null}  /* a workflow with no skill of its own never matches an entry that names none */
function wsFailed(){var o=[],seen={};((WS&&WS.sources)||[]).forEach(function(s){(s.subs||[]).forEach(function(b){if(b.failed&&!seen[b.trigger]){seen[b.trigger]=1;o.push(b)}})});return o}
function wfShort(it){var d=it.run?wfOf(it.run):null;if(!d&&W&&it.skill)d=(W.workflows||[]).filter(function(w){return w.skill===it.skill})[0];
  var n=d?(d.short||d.name||""):String(it.wfName||"").split(" · ").slice(-1)[0]||short(it),c=String(it.category||"");
  if(c&&n.toLowerCase().indexOf(c.toLowerCase()+" ")===0&&/\s/.test(n.slice(c.length+1).trim()))n=n.slice(c.length+1).replace(/^./,function(x){return x.toUpperCase()});return n}
function short(it){return(it.skill||"").replace(/^workflow-/,"")||"the right agent"}
function build(){
  var items={},reqs={};
  function get(k){return items[k]||(items[k]={key:k,wf:/^wf-/.test(k)?k:"",name:"",attempts:[],events:[],ledger:[],entry:"",skill:"",input:null})}
  B.runs.forEach(function(r){if(r.kind!=="run"&&r.kind!=="batch")reqs[r.id]=r});
  /* a loop workflow's run (core-architect rule 33, run_item.py batch) is one row: the items that went round its loop
     live inside it, on its run page, never as rows of their own */
  var bkey={};B.runs.forEach(function(b){if(b.kind==="batch")bkey[b.group+"|"+b.skill]=b});
  B.runs.forEach(function(r){
    if(r.kind==="batch")return;
    if(r.kind==="run"){var it=get(r.wf||r.id);it.attempts.push(r);if(!it.name)it.name=r.label;it.events.push({t:r.started||r.last,group:r.group,kind:"run"});if(r.via&&!it.skill)it.skill=r.via;return}
    (r.steps||[]).forEach(function(s){
      var m=/^forked\s*→\s*(\S+)/.exec(s.step||"");
      if(m){var run=B.runs.filter(function(x){return x.id===m[1]})[0],k=run?(run.wf||run.id):m[1].replace(/-a\d+$/,"");var it=get(k);if(s.entry)it.entry=s.entry;else if(!it.entry&&r.entry)it.entry=r.entry;if(s.skill&&!it.skill)it.skill=s.skill;if(!it.name&&s.label)it.name=s.label}
      var lk=RunPath.linkOf(s);if(lk){var it2=get(s.link_wf);if(!it2.name)it2.name=s.label||s.link_wf;if(!it2.entry)it2.entry=s.entry||r.entry||"";
        it2.events.push({t:ts(s.t)||r.started,group:r.id,kind:lk})}
    })});
  (B.ledger||[]).forEach(function(row){if(!row.wf)return;var it=get(row.wf);it.ledger.push(row);if(row.label&&!it.name)it.name=row.label;if(row.entry&&!it.entry)it.entry=row.entry;if(row.skill&&!it.skill)it.skill=row.skill;if(row.input)it.input=row.input;
    if(row.status==="pulled"&&!row.manual)it.events.push({t:ts(row.t),group:row.run,kind:"pulled"});
    if(row.status==="queued")it.events.push({t:ts(row.t),group:row.run,kind:"queued"})});  /* kept by a run that is about to run it */
  var out=[];
  Object.keys(items).forEach(function(k){var it=items[k];
    var del=it.ledger.filter(function(r){return r.status==="deleted"}).pop();
    if(del){var dt=ts(del.t);it.events=it.events.filter(function(e){return e.t>dt});it.attempts=it.attempts.filter(function(r){return(r.started||0)>dt});
      it.ledger=it.ledger.filter(function(r){return ts(r.t)>dt})}
    if(!it.events.length&&!it.attempts.length)return;
    if(it.attempts.some(function(a){return a.batch})&&it.attempts[it.attempts.length-1].batch)return; /* inside a loop's run */
    it.events.sort(function(a,b){return a.t-b.t});
    it.attempts.sort(function(a,b){return(a.attempt||0)-(b.attempt||0)||(a.started||0)-(b.started||0)});
    /* found again by a later check (already handled): the item stays with the run that handled it, at that run's time;
       the check gets its own row (checkOnly, below) */
    var real=it.events.filter(function(e){return e.kind!=="seen"}),seenEv=it.events[it.events.length-1];
    var last=real.length?real[real.length-1]:seenEv,run=it.attempts[it.attempts.length-1],lrow=it.ledger[it.ledger.length-1]||{};
    it.run=run||null;it.time=last?last.t:(run&&run.last)||0;it.first=it.events.length?it.events[0].t:it.time;it.group=last?last.group:(run&&run.group)||"";
    it.seen=!!(seenEv&&seenEv.kind==="seen");it.seenAt=it.seen?seenEv.t:0;it.isNew=!!(last&&last.kind!=="seen"&&it.attempts.length<=1);
    var lastRunT=run?(run.started||0):0;
    if(lrow.status==="skipped")it.st="skipped";
    else if(last&&last.kind==="queued"&&(!run||last.t>lastRunT))it.st=reqs[last.group]&&reqs[last.group].state!=="done"&&reqs[last.group].state!=="stalled"?"queued":"notrun"; /* its run stopped before reaching it: not run */
    else if(!run||(last&&last.kind==="pulled"&&last.t>=lastRunT))it.st=run||lrow.status==="pulled"?"notrun":"done";
    else{var e=run.end||{};it.st=run.state==="running"||run.state==="scanning"?"running":run.state==="waiting"?"needs":run.state==="stalled"?"stopped":(run.steps||[]).some(function(x){return x.status==="failed"})?"failed":e.attention==="action"?"needs":e.attention==="review"?"check":"done"}
    var man=it.ledger.filter(function(r){return r.manual}).pop();
    if(man&&ts(man.t)>=lastRunT&&!(last&&last.t>ts(man.t))){var ms={pulled:"notrun",marked_done:"done",marked_needs:"needs",skipped:"skipped"}[man.status];if(ms){it.st=ms;it.manualAt=ts(man.t)}}
    if(!it.name)it.name=it.wf||k;
    var rn=RunPath.runName(it.name);if(run&&run.rerun_of)rn.tags=RunPath.runNameOf(Object.assign({},run,{label:rn.name})).tags.concat(rn.tags.filter(function(t){return!/^Answered|^Rerun/.test(t)}));it.name=rn.name;it.nameTags=rn.tags.filter(function(t){return t!=="Test"}); /* RUN-TRACE.md, Run names: the item's own name; a test already has its tag */
    if(bkey[it.group+"|"+it.skill]&&!run)return; /* kept for a loop's run, not started yet: the run's row says so */
    var nm=wfNames(run?wfOf(run):null,it.skill);it.wfName=nm.name;it.path=run?nm.path:"";it.route=routeOf(run);it.area=nm.area;  /* the path (e.g. Check B) is only known once it has run */
    it.trigger=entryLabel(it.entry);
    var trow=it.ledger[it.ledger.length-1];it.isTry=!!(trow&&trow.try);it.tryReal=!!(trow&&trow.try_real);it.isTest=!!(trow&&(trow.test||trow.try&&!trow.try_real))||/^test:/.test(k); /* a try is a test on real data (core-dispatcher, Tests): both show in the Tests view */it.testSrc=!it.isTest?"":(trow&&trow.sample)||(run&&run.sample)?"sample":it.isTry?"real data":"recorded"; /* a try (a new workflow's run on real data, sends held back) is real work: it shows with the rest, tagged */ /* its latest line decides: an item tested before it ran for real (a new workflow's first runs) is real work now */
    var erow=it.ledger.filter(function(r){return r.expect&&r.trace}).pop();  /* the workflow run's expected path; a trigger test's "carries on" is not one */it.expect=erow?erow.expect:"";it.tcase=erow?erow.case:"";it.tversion=(it.ledger.filter(function(r){return r.version}).pop()||{}).version||"";
    var nrm=function(x){return String(x||"").replace(/^If:\s*/,"").trim()};
    var rrow=it.ledger.filter(function(r){return r.result}).pop();  /* a trigger test: no run, the dispatcher recorded how the trigger sorted it */
    it.sortRes=it.isTest&&rrow?rrow.result:"";it.sortExpect=rrow?rrow.expect||"":"";
    /* Status is the workflow run's status: pass / fail only from a run that is still the item's latest state */
    it.testRes=!it.isTest||!it.expect||!run||it.st==="notrun"?"":it.st==="running"?"running":!it.route?"":nrm(it.route)===nrm(it.expect)?"pass":"fail";
    var tp=String(it.trigger||"").split(" · ");it.from=it.entry?(tp.length>1?tp.slice(1).join(" · "):it.trigger):"You";
    it.category=it.area||(tp.length>1?tp[0]:"")||"Other";
    var cat=W&&W.categories?Object.keys(W.categories).map(function(k){return W.categories[k]}).filter(function(c){return c.name===it.category&&!c.parent})[0]:null;it.tone=cat?cat.tone:"none";
    out.push(it)});
  /* a trigger run that ran no item (nothing kept, or every item already handled) is still a run: its own row, its
     outcome the request's end line (RunPath.checkOnly) */
  Object.keys(reqs).forEach(function(id){var r=reqs[id];if(!RunPath.checkOnly(r)||out.some(function(i){return i.group===id}))return;
    var ek=(r.matches||[]).map(function(m){return m.entry}).filter(Boolean)[0]||"",en=((B.entries||[]).filter(function(x){return x.id===ek})[0])||{id:ek},def=W?wfOfEntry(en):null;
    var nm=wfNames(def,en.workflow),e=r.end||{},q=String(r.request||""),seen=RunPath.seenSteps(r).length,t=r.started||0;
    var vd=String(e.verdict||"").replace(/\*\*/g,"")||(seen?"Nothing new: "+seen+" already handled":"Nothing new");
    var tp=String(entryLabel(ek)).split(" · "),cat=W&&W.categories?Object.keys(W.categories).map(function(k){return W.categories[k]}).filter(function(c){return c.name===(nm.area||tp[0])&&!c.parent})[0]:null;
    var st=r.state==="stalled"?"stopped":(r.steps||[]).some(function(x){return x.status==="failed"})?"failed":e.attention==="action"?"needs":e.attention==="review"?"check":"nothing";
    out.push({key:"req:"+id,isReq:true,req:r,wf:"",name:vd,label2:vd,nameTags:[],attempts:[],events:[{t:t,group:id,kind:"check"}],ledger:[],entry:ek,skill:en.workflow||"",input:null,
      run:null,time:t,first:t,group:id,st:st,wfName:nm.name,path:"",route:"",area:nm.area,trigger:entryLabel(ek),from:tp.length>1?tp.slice(1).join(" · "):entryLabel(ek),
      category:nm.area||(tp.length>1?tp[0]:"")||"Other",tone:cat?cat.tone:"none",isTry:!!r.try,tryReal:!!(r.try&&r.try_real),isTest:!!(r.try&&!r.try_real)||/^\s*test\b/i.test(q),testSrc:r.try?"real data":"recorded",testRes:"",expect:"",seenN:seen,isNew:false})});
  Object.keys(bkey).forEach(function(k){var b=bkey[k],e=b.end||{},def=W?wfOf(b):null,nm=wfNames(def,b.skill),ek=b.entry||"",t=b.started||0;
    var tp=String(entryLabel(ek)).split(" · "),cat=W&&W.categories?Object.keys(W.categories).map(function(c){return W.categories[c]}).filter(function(c){return c.name===(nm.area||tp[0])&&!c.parent})[0]:null;
    var st=b.state==="running"||b.state==="scanning"?"running":b.state==="waiting"?"needs":b.state==="stalled"?"stopped":(b.steps||[]).some(function(x){return x.status==="failed"})?"failed":e.attention==="action"?"needs":e.attention==="review"?"check":"done";
    var its=B.runs.filter(function(x){return x.batch===b.id}).length,vd=String(e.verdict||"").replace(/\*\*/g,"");
    var subs=B.runs.filter(function(x){return x.batch===b.id&&x.wf}).map(function(x){return{wf:x.wf,name:x.label||x.wf}}); /* its items' IDs: ticking the run ticks them */
    out.push({key:"run:"+b.id,isBatch:true,subs:subs,run:b,wf:"",name:b.label||nm.name,label2:(vd||b.label||"")+(its&&!vd?" · "+its+" items":""),nameTags:[],attempts:[b],events:[{t:t,group:b.group,kind:"run"}],ledger:[],entry:ek,skill:b.skill||"",input:null,
      time:b.last||t,first:t,group:b.group,st:st,wfName:nm.name,path:"",route:"",area:nm.area,trigger:entryLabel(ek),from:tp.length>1?tp.slice(1).join(" · "):entryLabel(ek),
      category:nm.area||(tp.length>1?tp[0]:"")||"Other",tone:cat?cat.tone:"none",isTry:!!b.try,tryReal:!!(b.try&&b.try_real),isTest:!!(b.test||b.try&&!b.try_real),testSrc:b.try?"real data":"recorded",testRes:"",expect:"",isNew:false})});
  /* a request that stopped before it ran anything (a system to set up) needs nobody once its trigger has run since */
  out.forEach(function(i){if(i.isReq&&i.st==="needs"&&out.some(function(x){return x!==i&&x.entry===i.entry&&x.time>i.time&&!x.isTest&&/^(done|nothing|check)$/.test(x.st)}))i.st="stopped"});
  /* automatic runs that never happened (watch.py failures): one row per workflow, until it next runs */
  wsFailed().forEach(function(x){var f=x.failed,ek=x.trigger,en=((B.entries||[]).filter(function(e){return e.id===ek})[0])||{id:ek,workflow:x.workflow},def=W?wfOfEntry(en):null,nm=wfNames(def,en.workflow),t=ts(f.last);
    var cat=W&&W.categories?Object.keys(W.categories).map(function(k){return W.categories[k]}).filter(function(c){return c.name===nm.area&&!c.parent})[0]:null;
    var tx=(f.n>1?f.n+" automatic runs":"An automatic run")+" didn’t happen: "+f.why;
    out.push({key:"fail:"+ek,isFail:true,fail:f,sweep:x.sweep,wf:"",name:tx,label2:tx,nameTags:[],attempts:[],events:[],ledger:[],entry:ek,skill:en.workflow||"",input:null,run:null,time:t,first:t,group:"fail:"+ek,st:"failed",
      wfName:nm.name,path:"",route:"",area:nm.area,trigger:entryLabel(ek),from:"",category:nm.area||"Other",tone:cat?cat.tone:"none",isTry:false,isTest:false,testSrc:"",testRes:"",expect:"",isNew:false})});
  /* a name every run of a workflow shares (a status page is the same page each time) tells them apart by nothing: such a
     row shows its outcome instead (RUN-TRACE.md, Run names) */
  var nmc={};out.forEach(function(it){var k=(it.wfName||it.skill||"")+"|"+it.name;nmc[k]=(nmc[k]||0)+1});
  out.forEach(function(it){if(it.isReq||it.isBatch||it.isFail)return;var e=it.run&&it.run.end;it.label2=(nmc[(it.wfName||it.skill||"")+"|"+it.name]>1||it.run&&e&&e.said)&&e&&e.verdict?String(e.verdict).replace(/\*\*/g,""):it.name});
  /* "New" marks only what the latest pull-in brought in for the first time */
  var used={};out.forEach(function(it){used[it.group]=1});
  var latest=Object.keys(reqs).filter(function(k){return used[k]}).map(function(k){return reqs[k]}).sort(function(a,b){return(b.started||0)-(a.started||0)})[0];
  out.forEach(function(it){it.isNew=!!(latest&&it.group===latest.id&&it.isNew)});
  /* a try that waited on you stops saying so once its workflow is published (the fix went into the workflow, so there
     is nothing left to answer) */
  out.forEach(function(it){var d=it.run&&it.run.try&&W?wfOf(it.run):null;if(it.st==="needs"&&d&&d.category&&d.category!=="new")it.st="done"});
  return{items:out,reqs:reqs}}
/* what waits on the user: the Inbox's "Needs you" view */
function needs(i){return!i.isTest&&/^(needs|failed|check)$/.test(i.st)}
return{set:set,build:build,needs:needs,ts:ts,wfOf:wfOf,routeOf:routeOf,catPath:catPath,wfNames:wfNames,entryLabel:entryLabel,wfOfEntry:wfOfEntry,wsFailed:wsFailed,wfShort:wfShort,short:short}})();
