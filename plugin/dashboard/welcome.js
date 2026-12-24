/* The welcome (the plugin's demo): a pop-up in front of the Build page's Overview while nothing has run here and it
   hasn't been skipped. Copy puts a step's line on the clipboard for the chat; the pop-up fades out by itself once the
   first run starts, and the page goes to that run. Skip closes it for good. Left open or unfinished, it shows for a day
   from when it was first seen, then never again: running the demo is the user's choice, so nothing else asks for it.
   "/delegate:start" is a new welcome (demo.since).
   Welcome.show(board, workflows, on the Overview) is called whenever the page has new data or another view. */
window.Welcome=(function(){
var B=null,W=null,HOME=false,RAN=false;
function esc(s){return String(s==null?"":s).replace(/[&<>"]/g,function(c){return{"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]})}
var CSS=`.wpop{position:fixed;inset:0;z-index:60;display:flex;align-items:safe center;justify-content:center;padding:24px;background:rgba(20,20,19,.34);--ink:var(--fg);--ink2:color-mix(in srgb,var(--fg) 88%,var(--bg));--line:var(--bd);opacity:1;transition:opacity .7s ease}
.wpop.out{opacity:0;pointer-events:none}
.wpop .wbox{position:relative;width:min(680px,100%);max-height:calc(100vh - 48px);overflow-y:auto;box-sizing:border-box;padding:56px 64px 48px;display:flex;flex-direction:column;align-items:center;gap:22px;text-align:center;border-radius:20px;background:var(--bg);color:var(--ink);box-shadow:0 30px 80px rgba(20,20,19,.28);font-family:Inter,system-ui,sans-serif}
.wpop .wskip{position:absolute;top:14px;right:16px;display:flex;align-items:center;gap:6px;min-height:36px;padding:0 12px;border:0;border-radius:8px;background:transparent;color:var(--ink2);font:inherit;font-size:13px;cursor:pointer}
.wpop .weye{font-size:12px;font-weight:600;letter-spacing:.06em;text-transform:uppercase;color:var(--acc)}
.wpop h1{margin:0;font-family:"Space Grotesk",Inter,sans-serif;font-size:44px;line-height:1.06;letter-spacing:-.02em;font-weight:600}
.wpop .wlead{margin:0;max-width:470px;font-size:16px;line-height:1.55;color:var(--ink2)}
.wpop .wsteps{list-style:none;width:100%;margin:10px 0 0;padding:0;text-align:left}
.wpop .wsteps li{display:flex;flex-direction:column;gap:16px;padding:16px 0;border-top:1px solid var(--line);font-size:14px;font-weight:500;color:var(--mut)}
.wpop .wsteps li:first-child{border-top:0}
.wpop .wsteps li.on{padding:18px 0 22px}.wpop .wsteps li.on:first-child{padding-top:4px}
.wpop .wsteps li.ok{color:var(--ink2)}
.wpop .wst{display:flex;align-items:flex-start;gap:12px;line-height:24px}
.wpop .wst label,.wpop .wst .wt{flex:1;min-width:0}
.wpop .on .wst label{font-size:16px;font-weight:600;color:var(--ink);text-wrap:pretty}
.wpop .wnum{display:inline-flex;flex:none;align-items:center;justify-content:center;width:24px;height:24px;border-radius:50%;background:var(--pill);color:var(--mut);font-size:12px;font-weight:700}
.wpop .on .wnum{background:var(--acc);color:var(--card);font-size:13px}.wpop .ok .wnum{background:#2f8a4a;color:#fff}
.wpop .wlink{flex:none;border:0;background:none;padding:0;font:inherit;font-size:13px;line-height:24px;color:var(--acc);cursor:pointer;text-decoration:underline}
.wpop .wcmd{display:flex;align-items:center;gap:12px;padding:10px 10px 10px 22px;border:2px solid var(--ink);border-radius:16px;background:var(--card)}
.wpop .wcmd input{flex:1;min-width:0;border:0;outline:0;background:transparent;font:inherit;font-size:22px;font-weight:600;color:var(--ink)}
.wpop .wcopy{min-height:52px;border:0;border-radius:11px;padding:0 26px;background:var(--acc);color:var(--card);font:inherit;font-size:16px;font-weight:600;cursor:pointer}
.wpop .wcopy.ok{background:#2f8a4a;color:#fff}
.wpop .wfacts{font-size:12.5px;color:var(--mut)}
@media (max-width:640px){.wpop .wbox{padding:48px 22px 32px}.wpop h1{font-size:32px}.wpop .wcmd{padding-left:14px}.wpop .wcmd input{font-size:17px}.wpop .wcopy{padding:0 16px}.wpop .on .wst{flex-wrap:wrap}.wpop .on .wst label{flex-basis:calc(100% - 36px)}.wpop .on .wlink{margin-left:36px}}`;
/* its styles and heading font, loaded the first time it shows */
function look(){if(document.getElementById("wm-pop-css"))return;var st=document.createElement("style");st.id="wm-pop-css";st.textContent=CSS;document.head.appendChild(st);
  var f=document.createElement("link");f.rel="stylesheet";f.href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600&family=Space+Grotesk:wght@500;600&display=swap";document.head.appendChild(f)}
var POP={copied:"",key:"",mem:undefined,timer:0};   /* mem: where the Memory app stands (/memory.json's view), undefined until it is known */
function popId(){return String(B&&B.demo&&B.demo.since||"1")}
function popClose(){try{localStorage.setItem("wm-welcome-closed",popId())}catch(e){}}
function popClosed(){try{var c=localStorage.getItem("wm-welcome-closed"),s=(localStorage.getItem("wm-welcome-seen")||"").split("|");
  if(c==="1"&&popId()!=="1"){popClose();return true}   /* skipped before welcomes had an id */
  return c===popId()||(s[0]===popId()&&Date.now()-Number(s[1])>864e5)}catch(e){return false}}
/* the first time this welcome is seen: its day starts, with no step skipped yet */
function popSeen(){try{if((localStorage.getItem("wm-welcome-seen")||"").split("|")[0]!==popId()){localStorage.setItem("wm-welcome-seen",popId()+"|"+Date.now());localStorage.removeItem("wm-welcome-skip")}}catch(e){}}
/* anything has run here (not a test), or a request is going: once true it stays true, so it isn't worked out every second */
function hasRuns(){if(RAN)return true;InboxItems.set(Object.assign({},B,{runs:(B.runs||[]).filter(function(r){return!r.debug})}),W,null);var o=InboxItems.build();
  return RAN=o.items.some(function(i){return!i.isTest})||Object.keys(o.reqs).some(function(k){var r=o.reqs[k];return r.state!=="done"&&r.state!=="stalled"&&Date.now()/1000-(r.started||0)<1800})}
function popWanted(){return HOME&&!!(B&&B.demo&&W)&&!popClosed()&&!hasRuns()}
/* The welcome's steps, one open at a time: 1. name and pin this chat ("delegate pin", which Claude does; only in the
   Claude app), 2. install the Memory app ("delegate set up memory"; only on a Mac), 3. run the first workflow. Each
   says what it will do. Step 1 is done once "delegate pin" is sent (welcomed.json), step 2 once the app is set up
   (/memory.json, asked every few seconds while the welcome is open); both can be skipped. */
function popSkips(){try{return(localStorage.getItem("wm-welcome-skip")||"").split(",").filter(Boolean)}catch(e){return[]}}
function popSteps(D){var m=POP.mem||{},half=!m.setup_done&&(m.view==="setting up"||m.view==="not running"),s=[];
  if(D.in_app)s.push({id:"pin",line:"delegate pin",done:!!D.pinned,
    full:"Name this chat “"+D.chat_name+"” and pin it to your sidebar, so you can always find it",
    name:"Name and pin this chat",ok:"This chat is named “"+D.chat_name+"” and pinned"});
  if(m.view&&m.view!=="unsupported")s.push({id:"memory",line:"delegate set up memory",done:!!m.setup_done&&m.view!=="not installed",
    full:half?"Finish setting up the Memory app: turn on its permissions in Delegate’s own window":"Install the Memory app, so Delegate learns how you work and finds jobs it could do for you",
    name:"Install the Memory app",ok:"The Memory app is installed",
    facts:(half?"Your":"Asks before it installs · your")+" notes go to Claude to be sorted · a few dollars on a typical day"});
  s.push({id:"run",line:D.phrase,full:"Run your first agent"+(D.step?": "+D.step:""),name:"Run your first agent",facts:D.facts||D.needs});
  return s}
function popCmd(st){var c=POP.copied===st.id;
  return'<div class="wcmd"><svg width="18" height="18" viewBox="0 0 16 16" fill="none" stroke="var(--acc)" stroke-width="1.6" aria-hidden="true"><path d="M3 8h9M9 4l4 4-4 4"/></svg><input id="wm-pop-cmd" readonly value="'+esc(st.line)+'"><button class="wcopy'+(c?" ok":"")+'" type="button" data-act="'+(st.id==="run"?"welcomecopy":"welcomeline")+'" data-step="'+st.id+'" data-line="'+esc(st.line)+'">'+(c?"Copied":"Copy")+"</button></div>"}
function popHtml(D){
  var S=popSteps(D),sk=popSkips(),n=S.length,at=S.filter(function(s){return!s.done&&sk.indexOf(s.id)<0})[0];
  return'<section class="wbox" role="dialog" aria-modal="true" aria-label="Welcome"><button class="wskip" type="button" data-act="welcomeskip">Skip <svg width="12" height="12" viewBox="0 0 12 12" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true"><path d="M3 3l6 6M9 3l-6 6"/></svg></button>'
   +'<div class="weye">Welcome</div><h1>Start automating<br>your work.</h1>'
   +'<p class="wlead">'+(n>1?(n>2?"Three":"Two")+" steps. For each one, copy the line,<br>paste it into the Claude chat and press Enter.":"Copy this line, paste it into the Claude chat and press Enter.")+'</p><ol class="wsteps">'
   +S.map(function(s,i){
      if(s===at)return'<li class="on" aria-current="step"><div class="wst">'+(n>1?'<span class="wnum">'+(i+1)+"</span>":"")+'<label for="wm-pop-cmd">'+esc(s.full)+"</label>"+(s.id==="run"?"":'<button class="wlink" type="button" data-act="welcomeskipstep" data-step="'+s.id+'">Skip this step</button>')+"</div>"+popCmd(s)+"</li>";
      return'<li'+(s.done?' class="ok"':"")+'><div class="wst"><span class="wnum">'+(s.done?"✓":i+1)+'</span><span class="wt">'+esc(s.done?s.ok:s.name+(sk.indexOf(s.id)>=0?": skipped":""))+"</span></div></li>"}).join("")
   +"</ol>"+(at.facts?'<div class="wfacts">'+esc(at.facts)+"</div>":"")+"</section>"}
/* where the Memory app stands, asked now and every few seconds while the welcome is open; no answer leaves its step out */
function popMemory(){if(POP.timer)return;
  function ask(){fetch("memory.json?ts="+Date.now(),{cache:"no-store"}).then(function(r){return r.ok?r.json():null}).catch(function(){return null}).then(function(j){
    if(j&&j.view)POP.mem={view:j.view,setup_done:!!j.setup_done};else if(POP.mem===undefined)POP.mem=null;
    if(!popWanted()){POP.timer=0;return}
    renderPop();POP.timer=setTimeout(ask,4000)})}
  POP.timer=1;ask()}
function renderPop(){var el=document.getElementById("wm-pop"),want=popWanted();
  if(!want){if(el&&!el.classList.contains("out")){el.classList.add("out");setTimeout(function(){if(el.classList.contains("out"))el.remove()},800)}return}
  look();popMemory();if(POP.mem===undefined)return;
  popSeen();
  var key=JSON.stringify([B.demo,POP.copied,POP.mem,popSkips()]);
  if(!el){el=document.createElement("div");el.id="wm-pop";el.className="wpop";document.body.appendChild(el);POP.key=""}
  el.classList.remove("out");
  if(POP.key!==key){el.innerHTML=popHtml(B.demo);POP.key=key}}
document.addEventListener("click",function(ev){var b=ev.target.closest&&ev.target.closest('[data-act="welcomecopy"],[data-act="welcomeline"],[data-act="welcomeskipstep"],[data-act="welcomeskip"]');if(!b)return;
  ev.stopPropagation();ev.preventDefault();var a=b.dataset.act;
  if(a==="welcomeline"){TopBar.copy(b.dataset.line,b);POP.copied=b.dataset.step;renderPop();return}
  if(a==="welcomeskipstep"){try{localStorage.setItem("wm-welcome-skip",popSkips().concat(b.dataset.step).join(","))}catch(e){}renderPop();return}
  if(a==="welcomecopy"){window.LAUNCH_FROM="welcome";TopBar.copy(B.demo.phrase,b);if(document.getElementById("wm-pop")){POP.copied="run";renderPop()}return}
  popClose();renderPop()},true);
document.addEventListener("keydown",function(ev){if(ev.key==="Escape"&&document.getElementById("wm-pop")&&popWanted()){popClose();renderPop()}});
/* the run its last line started, while it is going: the page goes to it (once) */
function started(){if(POP.copied!=="run")return null;var r=((B&&B.runs)||[]).filter(function(x){return x.from==="welcome"&&x.workflow&&x.state!=="done"&&x.state!=="stalled"})[0];if(r)POP.copied="";return r||null}
return{show:function(b,w,home){B=b;W=w;HOME=!!home;renderPop()},started:started}})();
