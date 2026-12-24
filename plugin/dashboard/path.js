/* path.js: One Path, drawn one way (Core steps UI). A kind's usual path, a case on it, a workflow's steps and a run
   all come to the board as a Path (scripts/path_model.py: build_workflows.py puts it on each workflow as "path" and
   on each kind as "path") and are drawn here, so they always look the same. Styles in path.css.

   A row: number · face (who moves it: ✦ the agent, You, or someone's initial; only who, never a state badge) · title
   (with what is inside it: "3 steps") and one grey line (who · how long · when it applies · whether it asks you) · the right side. With a case or a run
   the right side says where the step is, in words: "✓ Done" and when, a "Needs you" pill, "● Running", or a step
   still to come's switch; a step you changed carries a small tag after its title (o.tag).
   Clicking a step opens its sub-steps and, under them, "Why it works this way" (what it was built from).

   Path.list(path, o) -> html
     o.id        a key for this list (open steps are remembered per list)
     o.all       every step open (Summary / All)
     o.at        with a case: the number of the step (or sub-step, "2.1") it is on; steps before it are done
     o.closed    with a case: it ended, every step is done
     o.you       with a case: it waits for your yes at o.at (gold)
     o.live      with a case: the sub-step working now ("6.2"): "● Running" on its right; its parent says "on 6.2"
     o.sw(st)    with a case: the switch html for a step still to come (✦ Claude | You), or ""
     o.tag(st)   a small tag after the title ("Edited" when you changed what the step sends), or ""
     o.mark(st)  {call: n, was, wastitle, moved, added, skipped, sugg} its own call's marks on a step, or null
     o.under(st) html under a step's row (what it waits for your yes on, its call's line), or ""
     o.right(st) html for the right side (a plan's is empty), or null
     o.know      the Playbook tab is there: a step's "What it learned" ends with "See it in the Playbook" (data-ptab=
                 "knowledge", data-pbkey: the step's key); a step with nothing learned links to it plainly
     o.plan      a workflow's or a kind's plan: follows Simple | Details (Path.sw(), the switch the page draws beside its
                 tabs; one choice for every workflow, kept in this browser). Simple: titles only, each step's usual line
                 behind its ⓘ. What happened (o.said, o.trail) always shows
     o.brief     a picked item's, run's or case's steps: follow the same switch, what happened behind the ⓘ too. A step
                 that failed, waits for you or is running now keeps its line
     o.after(st) steps its own call adds after a step: [step], drawn with a dashed teal outline, or []
     o.ask(st)   with a case: "handle" or "ask", how the step is set
     o.trail(st) with a case: what happened at this step, oldest first: [{at, text, run, details: [[label, value]],
                 quote, files, tone: "fail"}] (Core steps UI 13). An opened step shows it as a dated trail, each line
                 opening to its sections (Path.detail: the run's own step line when o.stepOf(line, st) finds it, else the
                 line's details) and its run (run "memory": seen by memory before any run, no run to open); the usual
                 explainer moves behind a small "Usual path ›". A done step
                 with no lines says nothing was recorded there (o.noTrail: why, in a few words)
     o.before    a case's done step with nothing on it: when it was done by ("done before 18 Dec")
     o.said(st)  an item picked (a run, an example, a moment) without a trail: what happened on it at this step, as
                 its grey line in place of the usual one: "text" or {text, at}; null keeps the usual line
     o.attr(st)  a run: attributes for a step's row (the board's own click: what it read and gave), or ""
     o.state(st) a run: each step's own state instead of o.at: "done" | "you" (waits for your yes) | "fail" | "check"
                 (worth a look) | "now" (running) | "later"; a run has no switches
   Path.state.open[id + "|" + n] = true|false, kept between renders; clicks on [data-paopen] toggle it and call
   window.render(). The board writes nothing: switches and buttons copy a line for the chat ([data-copy]). */
var Path=(function(){
  function esc(s){return String(s==null?"":s).replace(/[&<>"']/g,function(c){return{"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]})}
  var state={open:{},pan:{},sel:{}};
  function num(n){return String(n).split(".").map(Number)}
  /* a before b in the path's order: "2" < "2.1" < "2.2" < "3" */
  function before(a,b){var x=num(a),y=num(b);for(var i=0;i<Math.max(x.length,y.length);i++){var p=x[i]==null?-1:x[i],q=y[i]==null?-1:y[i];if(p!==q)return p<q}return false}
  function stOf(st,o){if(o.state){var x=o.state(st);if(x)return x==="you"?"now":x}if(o.closed)return"done";if(!o.at)return"";
    var at=String(o.at),n=String(st.n);
    if(n===at)return"now";
    if(at.indexOf(n+".")===0&&(st.kids||[]).length)return"in";    /* the parent of the sub-step it is on */
    return before(n,at)?"done":"later"}
  function face(st,s){var f=st.face||{k:"ag",t:"✦"},n=f.k==="ag"?"The agent does this step":f.k==="you"?"You do this step":(f.name||f.t)+" does this step";
    /* their step, Claude drafts or chases for it: a small ✦ badge on their face */
    if(f.help&&f.k!=="ag")n+="; Claude "+f.help;
    return'<span class="pa-f pa-'+esc(f.k)+(f.help&&f.k!=="ag"?" pa-hp":"")+'" title="'+esc(n)+'">'+esc(f.t)+(f.help&&f.k!=="ag"?'<i class="pa-hb" aria-hidden="true">✦</i>':"")+"</span>"}
  /* an opened step's explainer (Core steps UI 1b): what happens there in plain words, **bold** kept from its
     "In short:"; then "good to know", one bullet each for what it learnt or decides there, its "when" in bold and
     what happens underlined, who taught it a link to Knowledge; then the facts with bold labels: where, how long,
     done when */
  function md(t){return esc(t).replace(/\*\*([^*]+)\*\*/g,"<b>$1</b>")}
  function goodToKnow(r,o){var t=String(r.t||""),g=String(r.g||""),m=t.match(/^([^:]{2,60}):\s+(.+)$/),h;
    if(g==="Decides")h="<b>Decides:</b> "+esc(t);
    else if(g==="Writes like")h="<b>Writes like</b> "+esc(t);
    else if(m){var res=m[2],c=res.search(/[,.;(]/),u=c>0?res.slice(0,c):res;h="<b>"+esc(m[1])+":</b> <u>"+esc(u)+"</u>"+esc(c>0?res.slice(c):"")}
    else h=esc(t);
    var f=r.f?(o.know?' \u00b7 <span role="button" tabindex="0" class="pa-src" data-ptab="knowledge">'+esc(r.f)+"</span>":' \u00b7 <span class="pa-src">'+esc(r.f)+"</span>"):"";
    return"<li>"+h+f+"</li>"}
  /* a kind's opened step (Core steps UI 15): a few plain sentences, **bold** and __underlined__, no labels; then one
     grey line, who · how long · whether it asks, and Knowledge */
  /* "What it learned" (the step's lessons, path_model._learned): each rule in a few words, where it was learnt
     under it and the version that added it; a guess amber. Opens under the step's grey line; its last link goes
     to the Playbook tab at this step's lines (data-pbkey) */
  function verChip(le){return le.guess?'<span class="pa-lv g">guess</span>':le.v?'<span class="pa-lv">'+esc(le.v==="draft"?"Draft":le.v)+"</span>":""}
  function learned(st,o,key,open){var L=st.learned||[];
    return open?'<div class="pa-lrn">'+L.map(function(le){return'<div class="pa-lr'+(le.guess?" g":"")+'"><b>'+esc(le.t)+"</b><small>"+(le.f?"from <u>"+esc(le.f)+"</u>":"")+verChip(le)+"</small></div>"}).join("")+
      (o.know?'<span role="button" tabindex="0" class="pa-wk pa-lpb" data-ptab="knowledge" data-pbkey="'+esc(st.key||st.title||"")+'">See it in the Playbook \u203a</span>':"")+"</div>":""}
  /* an opened step's written words (step_text.py): one plain sentence, then its possible answers and a few points, each
     a bullet; ans false: the answers are drawn as rows instead */
  function words(W,say,ans){var li=(ans?W.answers||[]:[]).map(function(a){return"<li><b>"+esc(a[0])+'</b> <i aria-label="then">\u2192</i> '+esc(a[1])+"</li>"})
      .concat((W.points||[]).map(function(a){return"<li><b>"+esc(a[0])+":</b> "+esc(a[1])+"</li>"}));
    return(say?'<p class="pa-sh">'+md(say)+"</p>":"")+(li.length?'<ul class="pa-bl">'+li.join("")+"</ul>":"")}
  /* the wording a step writes like: one block for each version of it ("out of warranty: …"), its blanks marked */
  function wording(t){return'<div class="pa-wd">'+String(t.pattern||"").split(/\s+\|\s+/).map(function(p,i){var m=/^([a-z][^:<]{1,40}):\s+([\s\S]+)$/.exec(p);
      return'<div><b>'+esc(m?m[1].charAt(0).toUpperCase()+m[1].slice(1):i?"Or":"Usually")+"</b><p>"+esc(m?m[2]:p).replace(/&lt;(.+?)&gt;/g,"<em>$1</em>")+"</p></div>"}).join("")+
      (t.from?"<small>Written like your reply to "+esc(t.from)+"</small>":"")+"</div>"}
  function prose(st,o){var T=st.told&&st.told.says?(st.detail||{}).template:null,wk=(o.id||"")+"|"+st.n+"|words",wo=!!state.open[wk];
    var h=st.told&&st.told.says?words(st.told,st.told.says,true):st.prose.map(function(p){return"<p>"+md(p).replace(/__([^_]+)__/g,"<u>$1</u>")+"</p>"}).join(""),
      L=st.learned||[],lk=(o.id||"")+"|"+st.n+"|learn",lo=!!state.open[lk],
      kl=L.length?'<span role="button" tabindex="0" class="pa-wk" data-patr="'+esc(lk)+'" aria-expanded="'+lo+'">What it learned \u00b7 '+L.length+' <i aria-hidden="true">'+(lo?"\u25b4":"\u25be")+"</i></span>":
        o.know?'<span role="button" tabindex="0" class="pa-wk" data-ptab="knowledge">Playbook \u203a</span>':"";
    if(T&&T.pattern)kl='<span role="button" tabindex="0" class="pa-wk" data-patr="'+esc(wk)+'" aria-expanded="'+wo+'">The wording it uses <i aria-hidden="true">'+(wo?"\u25b4":"\u25be")+"</i></span>"+(kl?" \u00b7 ":"")+kl;
    if(st.meta||kl)h+='<div class="pa-pm">'+esc(st.meta?st.meta.charAt(0).toUpperCase()+st.meta.slice(1):"")+(st.meta&&kl?" \u00b7 ":"")+kl+"</div>";
    if(L.length)h+=learned(st,o,lk,lo);
    if(T&&T.pattern&&wo)h+=wording(T);
    return'<div class="pa-ex pa-pr">'+h+"</div>"}
  function asRows(st,o){return/#/.test(((st.kids||[])[0]||{}).key||"")&&!(o.plan&&!o.state)}
  function explain(st,o){if((st.prose||[]).length)return prose(st,o);var R=st.why||[],F=st.facts||[],h="";
    var W=st.told||{};h+=words(W,W.says||st.short||(W.answers?st.line:""),!asRows(st,o));
    if(R.length)h+='<ul class="pa-gk">'+R.map(function(r){return goodToKnow(r,o)}).join("")+"</ul>";
    var fl=F.map(function(x){return"<b>"+esc(x[0])+"</b> "+esc(x[1])}),kl=o.know&&R.length?'<span role="button" tabindex="0" class="pa-wk" data-ptab="knowledge">Knowledge \u203a</span>':"";
    if(fl.length||kl)h+='<div class="pa-fx">'+fl.join(" \u00b7 ")+(fl.length&&kl?" \u00b7 ":"")+kl+"</div>";
    return h?'<div class="pa-ex">'+h+"</div>":""}
  function day(t){var m=String(t||"").match(/^(\d{4})-(\d\d)-(\d\d)/);if(!m)return esc(t||"");
    return+m[3]+" "+"Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(" ")[+m[2]-1]}
  function clock(t){var m=String(t||"").match(/T(\d\d:\d\d)/);return m?m[1]:""}
  /* a step that has happened on a case (Core steps UI 13): one dated line per thing that happened, each opening to
     what exactly happened (who, when, the words, what it read) and its run; the usual explainer one click away */
  function trailBox(st,o,T){var key=(o.id||"")+"|"+st.n,ex=explain(st,o);
    var usual=ex?{id:"usual",label:"Usual path \u203a",swap:true,html:ex.replace('class="pa-ex"','class="pa-ex pa-ex-u"')}:null;
    var lines=T.map(function(x){var z=trailStep(x,st,o),has=(x.details||[]).length||x.quote||(x.files||[]).length||x.run&&x.run!=="sample"&&x.run!=="memory";
      var ls=[],ev=has?detail(z,{key:key+"|ev",noFoot:true}):"";if(/class="pa-ds"/.test(ev))ls.push({id:"ev",label:"Evidence \u203a",html:ev}); /* only when there is something to show */
      if(x.run&&x.run!=="publish"&&x.run!=="sample"&&x.run!=="memory")ls.push({id:"run",label:"Open the run \u203a",attr:'data-showrun="'+esc(x.run)+'"'});
      if(usual)ls.push(usual);
      var q=x.quote||((z.io||{}).out||{}).quote;
      return{at:day(x.at),text:String(x.text||"").replace(/^\d{1,2} [A-Z][a-z]{2}:\s*/,""),tone:x.tone,sample:x.sample,quote:q,quoteFrom:x.quote_from||((z.io||{}).out||{}).quote_from||"",meta:ranOf(z),links:ls}});
    /* a step done before any run recorded it (the case came in past it): say so, never pass the usual off as it */
    return'<div class="pa-ex pa-ex-tr">'+opened({key:key,lines:lines,links:usual?[usual]:[],
      empty:'<p class="pa-tn">Nothing recorded at this step: '+esc(o.noTrail||"no run has reported what happened here")+".</p>"})+"</div>"}
  /* one step opened (RUN-TRACE-lines.md, "How a step opens"): the same labelled sections for any step, whatever it
     touched, each only when the step line has its field: Started from, Looked at, Evidence, Found, Because, Did,
     Asked you, Needs you; then how it ran. Drawn from what was recorded, never generated. z: a trace step line;
     o: {key (for the Looked at fold), foot: html for the footer's right side (Raw · Open the run · Usual path)} */
  var SKIP={seen:1,quote:1,quote_from:1,link:1,url:1,href:1,file:1,path:1,thread_ts:1,reply_ts:1,message_id:1,id:1,page:1};
  function sval(v){if(v==null)return"";if(Array.isArray(v))return v.map(sval).join(" · ");if(typeof v==="object")return Object.keys(v).map(function(k){return k+": "+sval(v[k])}).join(" · ");var t=String(v);return/^\d{4}-\d\d-\d\dT\d\d:\d\d/.test(t)?day(t)+", "+clock(t):t}
  function detail(z,o){o=o||{};z=z||{};var io=z.io||{},I=io.in||{},O=io.out||{},F=io.flags||{},h="",key=o.key||"";
    var sec=function(l,b){return b?'<div class="pa-ds"><span class="pa-dl">'+l+'</span><div class="pa-dv">'+b+"</div></div>":""};
    var kv=function(rows){return rows.map(function(r){return'<div class="pa-dk"><span>'+esc(r[0])+"</span><span>"+md(r[1])+(r[2]?'<em class="pa-dw">'+esc(r[2])+"</em>":"")+"</span></div>"}).join("")};
    /* Started from: the sentence the step wrote, else what it was given (ids and links left to Raw) */
    var inn=z.in?md(z.in):kv(Object.keys(I).filter(function(k){return!SKIP[k]&&k!=="sources"&&k!=="pages"&&!/(^|_)id$/.test(k)}).slice(0,3).map(function(k){return[k.replace(/_/g," "),sval(I[k])]}));
    /* Looked at: each thing it went through, kept or passed over; a long list folds after 5 */
    var seen=Array.isArray(O.seen)?O.seen:Array.isArray(I.sources)?I.sources:Array.isArray(I.pages)?I.pages:[],fk=key+"|seen",all=!!state.open[fk];
    var look=seen.length?seen.slice(0,all?seen.length:5).map(function(x){var p=String(x).split(" · "),last=p.length>1?p[p.length-1]:"",mk=/^(kept|stopped|skipped|carried on|earlier)/i.test(last)?last:"";if(mk)p.pop();
        p=p.filter(function(q,i){return!i||!(/\u2026/.test(q)||/^[\w+\/=.-]{14,}$/.test(q)&&!/\s/.test(q))}); /* ids stay in Raw */
        var on=!mk||/^(kept|carried)/i.test(mk);
        return'<div class="pa-dlk'+(on?"":" off")+'"><i>'+(on?"●":"○")+"</i><span>"+esc(p[0])+(p.length>1?' <small>'+esc(p.slice(1).join(" · "))+"</small>":"")+"</span>"+(mk?"<em>"+esc(mk.replace(/^stopped:\s*/i,""))+"</em>":"")+"</div>"}).join("")+
      (seen.length>5?'<button type="button" class="pa-dm" data-patr="'+esc(fk)+'" aria-expanded="'+all+'">'+(all?"Fewer":"+ "+(seen.length-5)+" more")+"</button>":""):"";
    /* Evidence: the exact words relied on, and a screenshot the step saved */
    var Q=O.quote==null?[]:[].concat(O.quote).filter(Boolean),qf=O.quote_from||"";
    var ev=Q.map(function(q){return'<blockquote class="pa-dq">“'+esc(q)+"”"+(qf?"<small>"+esc(qf)+"</small>":"")+"</blockquote>"}).join("")+
      (z.shot?'<a class="pa-dsh" href="'+esc(z.shot)+'" target="_blank" rel="noopener"><img src="'+esc(z.shot)+'" alt="Screenshot the step saved" loading="lazy"></a>':"");
    /* Found: the facts it pulled out, label: value, a flag beside one that looks wrong */
    var fk2=Object.keys(O).filter(function(k){return!SKIP[k]&&O[k]!=null&&O[k]!==""}),found=kv(fk2.slice(0,6).map(function(k){return[k.replace(/_/g," "),sval(O[k]),F[k]]}))+
      (fk2.length>6?'<div class="pa-dmore">+ '+(fk2.length-6)+" more under Raw</div>":"");
    /* Did: what it made, sent or changed */
    var M=z.made,did="";
    if(M&&M.name){var pv=M.preview,pic=typeof pv==="string"&&/\.(png|jpe?g|gif|webp|avif)$/i.test(pv)&&pv!==z.shot; /* the same picture shown once, as evidence */
      did='<div class="pa-dmd">'+(pic?'<img src="'+esc(pv)+'" alt="">':"")+'<div><span class="pa-dmk">'+esc(M.kind||"")+(pv&&pv.to?" · to "+esc(pv.to):"")+"</span><b>"+esc(pv&&pv.title||M.name)+"</b>"+(pv&&pv.line?"<span>"+esc(pv.line)+"</span>":"")+"</div></div>"+
        (M.href&&window.Steps?Steps.madeBtn({href:/^(https?:|shots\/|pages\/)/.test(M.href)?M.href:"",copy:M.href}):"")}
    /* Asked you, and the answer */
    var A=z.ask,ask=A?esc(A.q||"")+(A.show?kv(Object.keys(A.show).map(function(k){return[k,sval(A.show[k])]})):"")+
      '<div class="pa-dk"><span>Answer</span><span>'+esc(z.answer||(z.type==="Approved Automatically"?"Yes, automatically":z.status==="needs_user"?"Waiting for you":"Yes"))+"</span></div>":"";
    var need=z.status==="needs_user"&&!A?esc(z.next||z.result||"")+(z.why&&z.why!==z.result?'<div class="pa-dmore">'+esc(z.why)+"</div>":""):"";
    var bad=z.status==="failed"?esc(z.why||z.result||""):"";
    h+=sec("Started from",inn)+sec("Looked at",look)+sec("Evidence",ev)+sec("Found",found)+sec("Because",esc(z.because||(z.status!=="failed"&&z.status!=="needs_user"?z.why||"":"")))+
      sec("Did",did)+sec("Asked you",ask)+sec("Needs you",need)+sec("Went wrong",bad);
    if(!h)h='<p class="pa-tn">'+(z.memory?"Seen by memory before any run recorded this step: nothing more was kept.":"This step recorded only its result: "+esc(z.result||"nothing more")+".")+"</p>";
    var ran=o.noFoot?"":ranOf(z,true);
    return'<div class="pa-det">'+h+(ran||o.foot?'<div class="pa-dft"><span>'+esc(ran)+"</span>"+(o.foot||"")+"</div>":"")+"</div>"}
  /* how a step ran, in a few words: the system and the way in, who read it, a cost tag, and (when) the time */
  function ranOf(z,when){z=z||{};var V=z.via||{},cost=(z.tags||[]).filter(function(t){return/\$\d/.test(t)&&/haiku|read by|cost/i.test(t)})[0]||"";
    return[V.connection?V.connection.charAt(0).toUpperCase()+V.connection.slice(1):"",V.method==="connector"?"connector":V.method==="chrome"?"your Chrome":V.method==="browser"?"built-in browser":V.method||"",
      V.by?"read by "+V.by:"",z.lean?"read directly":"",cost.replace(/^Read by Haiku · /,""),when&&z.t&&clock(z.t)?day(z.t)+", "+clock(z.t):""].filter(Boolean).join(" · ")}
  /* ONE way to open a step, for a run's step and a case's step alike (Core steps UI 15, RUN-TRACE-lines.md "How a
     step opens"): dated lines in plain words (a run's step: one line; a case's: one per thing that happened, oldest
     first); the picked line's exact words (its quote) under it; then one grey line saying how it ran, with its links.
     Each link opens in place under that line, one at a time, and closes on a second click: Evidence › (what it read and
     took from it: Path.detail's sections), Raw, Logic on a run's step; Evidence ›, Open the run ›, Usual path › on a
     case's. A link with swap (Usual path) shows in place of the lines, with "‹ Back to what happened".
     o: {key, lines:[{at, text, tone:"fail"|"wait", sample, quote, quoteFrom, meta, links}], empty (html when no lines),
         meta, links:[{id, label, html, attr (a link that goes elsewhere: its own attributes), swap}]} — a line's own
         meta and links win over o's; a line is picked by clicking it (the newest by default) */
  function opened(o){var key=o.key,Ls=o.lines||[],pk=state.sel[key],last=Ls.length-1;pk=pk!=null&&pk<=last?pk:last;
    var P=Ls[pk]||{},links=P.links||o.links||[],cur=state.pan[key]||"",sw=links.filter(function(l){return l.id===cur&&l.swap})[0];
    var btn=function(l){var on=l.id===cur;return l.attr?'<button type="button" class="pa-pl" '+l.attr+">"+esc(l.label)+"</button>":
      '<button type="button" class="pa-pl'+(on?" on":"")+'" data-pan="'+esc(key+"|"+l.id)+'" aria-expanded="'+on+'">'+esc(l.label)+"</button>"};
    var grey=function(m,ls){m=m||"";return m||ls.length?'<div class="pa-pg">'+(m?"<span>"+esc(m)+"</span>":"")+ls.map(btn).join("")+"</div>":""};
    if(sw)return'<div class="pa-op"><button type="button" class="pa-pl pa-back" data-pan="'+esc(key+"|"+sw.id)+'">‹ Back to what happened</button>'+sw.html+(sw.meta?grey(sw.meta,[]):"")+"</div>";
    var h=Ls.length?Ls.map(function(x,i){var dot="pa-td"+(x.tone==="fail"?" f":x.tone==="wait"?" w":i===last?" l":""),many=Ls.length>1;
      /* the time at the end of the line, grey, as a row's date is (a run's step has none: its row says it) */
      var line='<i class="'+dot+'"></i><span class="pa-tt">'+md(x.text||"")+(x.sample?' <span class="pa-ts" title="A sample line, not from a real run">sample</span>':"")+"</span>"+(x.at?'<span class="pa-tw2">'+esc(x.at)+"</span>":"");
      return many?'<button type="button" class="pa-tl pa-tlb'+(i===pk?" pk":"")+'" data-pasel="'+esc(key+"|"+i)+'" aria-pressed="'+(i===pk)+'">'+line+"</button>":'<div class="pa-tl">'+line+"</div>"}).join(""):(o.empty||"");
    var Q=P.quote==null?[]:[].concat(P.quote).filter(Boolean);
    h+=Q.map(function(q){return'<blockquote class="pa-pq">“'+esc(q)+"”"+(P.quoteFrom?"<small>"+esc(P.quoteFrom)+"</small>":"")+"</blockquote>"}).join("");
    h+=grey(P.meta!=null?P.meta:o.meta,links);
    var op=links.filter(function(l){return l.id===cur&&!l.attr})[0];
    if(op)h+='<div class="pa-pan">'+op.html+"</div>";
    return'<div class="pa-op">'+h+"</div>"}
  /* a case's trail line as a step line for detail(): the run's own step when the board has it (o.stepOf), else what
     the line itself carries: its details (Seen in → how it ran, Why → Because), its quote and files */
  function trailStep(x,st,o){var z=o.stepOf?o.stepOf(x,st):null;if(z)return z;
    var out={},via=null,because="";(x.details||[]).forEach(function(d){var l=String(d[0]);if(/^seen in$/i.test(l))via={connection:String(d[1])};else if(/^why$|^because$/i.test(l))because=String(d[1]).replace(/\*\*/g,"");else out[l]=d[1]});
    if(x.quote)out.quote=x.quote;if((x.files||[]).length)out.files=x.files;
    return{result:x.text,t:x.at,status:x.tone==="fail"?"failed":"done",because:because,via:via,io:{out:out},memory:x.run==="memory"}}
  function markTitle(st,m){if(m&&m.wastitle)return'<s class="pa-was">'+esc(m.wastitle)+"</s> → "+esc(st.title);return esc(st.title)}
  function markLine(st,m){if(m&&m.was!=null)return'<s class="pa-was">'+esc(m.was)+'</s> → <span class="pa-now">'+esc(m.now!=null?m.now:st.line)+"</span>";return md(st.line)}
  /* how much a plan's steps show: Simple (titles, the default) or Details (each step's line under it). One choice for
     every workflow, remembered in this browser; sw() is the switch, drawn at the right of the card's tabs */
  var VK="dlg.stepsView",view=null;
  function simple(){if(view==null){try{view=localStorage.getItem(VK)||"simple"}catch(e){view="simple"}}return view!=="details"}
  function sw(){var s=simple(),b=function(id,l,on,t){return'<button type="button" data-paview="'+id+'" aria-pressed="'+on+'" title="'+t+'">'+l+"</button>"};
    return'<span class="c-seg pa-vw" role="group" aria-label="How much the steps show">'+b("simple","Simple",s,"Each step’s title; its ⓘ says what it does")+b("details","Details",!s,"What each step does, under its title")+"</span>"}
  var II='<svg width="15" height="15" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" aria-hidden="true"><circle cx="8" cy="8" r="6.5"/><path d="M8 7.4v3.6M8 5h.01"/></svg>';
  function info(st,said){var t=String(said||st.line||"").trim();return t?'<button type="button" class="pa-ii" data-tip="'+esc(t)+'" data-tipc="1" aria-label="'+esc((st.title||"")+": "+t.replace(/\*\*/g,""))+'">'+II+"</button>":""}
  /* what a step holds, in quiet words after its title: the sub-steps it opens to ("2 steps"). A decision says nothing:
     its title is the question, and opening it shows the answers */
  function inside(st){var n=(st.kids||[]).length;
    return n&&!/^\d+ ways?$/.test(st.out||"")?'<span class="pa-nin">'+n+" step"+(n===1?"":"s")+"</span>":""}
  function row(st,o,lvl){
    /* on a plan a decision's answers are bullets under its sentence; on a run or an example they stay rows, so the one
       taken can be marked */
    var W=st.told||{},K=st.kids||[],bl=(W.answers||[]).length&&/#/.test((K[0]||{}).key||"")&&!asRows(st,o);
    var s=stOf(st,o),key=(o.id||"")+"|"+st.n,kids=bl?[]:K,open=key in state.open?!!state.open[key]:!!K.length&&(o.all||s==="now"||s==="in");
    var m=o.mark?o.mark(st):null,live=o.live&&String(o.live)===String(st.n),T=o.trail?o.trail(st)||[]:[],
      tap=kids.length||(st.why||[]).length||st.short||W.says||(W.answers||[]).length||(st.facts||[]).length||(st.prose||[]).length||T.length;
    var cls="pa-g"+(lvl?" pa-kid":"")+(s?" pa-"+s:"")+(open?" open":"")+(s==="now"&&(o.you||o.state&&o.state(st)==="you")?" pa-you":"")+(live?" pa-live":"")+(m&&m.added?" pa-add":"")+(m&&m.skipped?" pa-skip":"")+(m?" pa-call":"")+(o.cls?" "+(o.cls(st)||""):"");
    var right=o.right?o.right(st):null,ownRight=right!=null&&right!=="",none=false;
    if(right==null){
      if(s==="in"&&o.live&&String(o.live).indexOf(st.n+".")===0)right='<span class="pa-on">on '+esc(o.live)+" ▾</span>";
      else if(s==="now"&&!live&&!o.state)right=o.you?'<span class="pa-st y">Needs you</span>':'<span class="pa-here">Now</span>';
      else{right="";none=true}}
    /* a case picked (o.trail): the grey line says what happened on it at this step, the newest line, dated on the
       right; a step it passed with nothing recorded says so; a step not reached yet keeps the usual line */
    var cl=T.length?T[T.length-1]:null,plan=markLine(st,m),line=plan;
    /* the step waiting on you: what you need to do (o.nowLine), not the last note about it */
    if(s==="now"&&o.nowLine){line='<span class="pa-sc pa-do">'+md(o.nowLine)+"</span>";cl=null}
    else if(cl){line='<span class="pa-sc">'+md(String(cl.text||"").replace(/^\d{1,2} [A-Z][a-z]{2}:\s*/,""))+(T.length>1?' <i>+'+(T.length-1)+" more</i>":"")+"</span>";
      if(none)right=esc(day(cl.at)+(clock(cl.at)?", "+clock(cl.at):""))}
    else if(o.said&&(cl=o.said(st))&&(cl.text||typeof cl==="string")){line='<span class="pa-sc">'+md(cl.text||cl)+"</span>";
      if(cl.at&&none)right=esc(day(cl.at)+(clock(cl.at)?", "+clock(cl.at):""))}
    /* a step it passed with nothing recorded: the step's own short explainer, never a bare "done"; "not needed" when it
       closed before this step */
    else if(o.trail&&s==="done"&&o._after&&o._after[st.n])line='<span class="pa-sn">not needed: it closed before this</span>';
    /* where the step is, in words on the right (Proposal C): done, needs you, running */
    /* Simple (o.plan, a workflow's or a kind's plan): the title alone, its usual line behind an ⓘ; what happened (an
       example's, a case's) and a change's old and new words always show */
    var calm=o.brief&&!live&&s!=="now"&&s!=="fail"&&s!=="check",told=calm&&cl?String(cl.text||cl).replace(/^\d{1,2} [A-Z][a-z]{2}:\s*/,""):"";
    var tuck=simple()&&(o.plan||calm)&&(line===plan||!!told)&&!(m&&m.was!=null),ii=tuck?info(st,told):"";if(tuck)line="";
    var stf=o.at||o.closed||o.state,ys=s==="now"&&(o.you||o.state&&o.state(st)==="you");
    /* done: "✓ Done" alone, with the date it happened when a line recorded one (never "decides" or what it makes:
       that is the plan's, not what happened); done with nothing recorded, when the case says so ("before 14 Dec") */
    if(stf&&s==="done"){var dd=cl&&typeof cl.at==="string"&&cl.at?esc(day(cl.at)+(clock(cl.at)?", "+clock(cl.at):"")):o.trail&&!(o._after&&o._after[st.n])?esc(String(o.before||"").replace(/^done\s*/,"")):"";
      if(ownRight&&!dd)dd=right; /* the page's own (a run's: how long it took) */
      right='<span class="pa-st d">✓ Done</span>'+(dd?'<span class="pa-sd">'+dd+"</span>":"")}
    else if(ys&&o.state)right='<span class="pa-st y">Needs you</span>';
    else if(live)right='<span class="pa-st r">● Running</span>';
    var tags=(o.tag?o.tag(st)||"":"")+((o.plan||o.sw&&s==="later")&&(st.always||st.if_new)?'<span class="pa-asks">'+(st.always?"asks you":"asks if new")+"</span>":"")+(m&&m.call?'<span class="pa-cc" title="Its own call changed this step">◇ its call'+(m.call>1?" "+m.call:"")+"</span>":"")+(m&&m.moved?'<span class="pa-mv">'+esc(m.moved)+"</span>":"")+(m&&m.added?'<span class="pa-mv">+ added</span>':"");
    var sw=o.sw&&(s==="later"||s==="now"&&o.swNow)?o.sw(st):""; /* o.swNow: the step waiting on you gets one too */
    var A=o.attr?o.attr(st)||"":"";
    var h='<div class="'+cls+'"'+(tap?' data-paopen="'+esc(key)+'" aria-expanded="'+open+'" role="button" tabindex="0"':"")+'><div class="pa-r'+(A?" pa-tap":"")+'"'+(A?" "+A:"")+'><span class="pa-n">'+esc(st.shown||st.n)+"</span>"+face(o.face?Object.assign({},st,{face:o.face(st)||st.face}):st,s)+
      '<span class="pa-t"><b>'+markTitle(st,m)+ii+inside(st)+tags+"</b>"+(tuck?"":'<span class="pa-s">'+line+"</span>")+"</span>"+
      '<span class="pa-o">'+(sw?sw+(m&&m.sugg?'<span class="pa-sg">◇ suggested</span>':""):right)+"</span>"+(tap||A?'<span class="pa-cv" aria-hidden="true">\u203a</span>':'<span class="pa-cv" aria-hidden="true"></span>')+"</div>"+(o.under&&o.under(st)?'<div class="pa-u">'+o.under(st)+"</div>":"")+"</div>";
    /* an opened step is a drawer (Core steps UI 14): its row tinted, what it opened in a white tray inside it */
    if(open&&tap){var ex=T.length||o.trail&&s==="done"?trailBox(st,o,T):explain(st,o);
      h='<div class="pa-dw'+(lvl?" pa-dw-k":"")+'">'+h+ex+(kids.length?'<div class="pa-in">'+kids.map(function(k){return row(k,o,1)}).join("")+"</div>":"")+"</div>"}
    return h}
  function list(path,o){o=o||{};
    var flat=[];(path||[]).forEach(function(st){flat.push(st)});
    /* a closed case: the steps after the last one anything happened at were never needed */
    o._after={};if(o.trail&&o.closed){var li=-1;flat.forEach(function(st,i){if((o.trail(st)||[]).length)li=i});
      if(li>-1)flat.slice(li+1).forEach(function(st){o._after[st.n]=1})}
    return'<div class="pa-l">'+(path||[]).map(function(st){return row(st,o,0)+
      (o.after?o.after(st):[]).map(function(x){return row(x,o,0)}).join("")}).join("")+"</div>"}
  /* an agent idea's steps (a deep dive's map route, or an idea's path or kind: {label, by, who, what, where, asks,
     waits, when, check_in, tracker, done_when, makes}) as a Path, so an idea draws its steps exactly as the workflow it
     becomes (path_model.py from_kind does the same on the server). o.ways(i): the other ways that branch after step i,
     [{label, steps:[{label}], back (a step number to rejoin, or 0: it ends), ends, count}], drawn as its sub-steps
     ("3.1 Usually · carries on", "3.2 <way> · ends") as a workflow's decision is. o.stages: [{title, a, b, achieves}]
     with more than MAX steps: each stage a step and its steps the sub-steps, as a long workflow is. */
  function app(w){return String(w||"").trim().split(/[\s·(,\/;:]/)[0].slice(0,16)}
  function faceOf(x){var b=String(x.by||"").trim(),l=b.toLowerCase();
    if(!b&&x.who==="other")b=/^you\b/i.test(x.label||"")?"you":"Someone else",l=b.toLowerCase();
    if(/^you\b/.test(l))return{k:"you",t:"You",name:"You"};
    if(!b||/tracker|claude|agent|delegate/.test(l))return{k:"ag",t:"✦",name:"The agent"};
    var nm=b.replace(/^the\s+/i,"");return{k:"oth",t:nm.charAt(0).toUpperCase(),name:nm.charAt(0).toUpperCase()+nm.slice(1)}}
  function stepOf(x,n){var f=faceOf(x),asks=x.asks==="always"?"always asks you":x.asks==="if_new"?"asks you first if it’s new":x.asks||x.check_in?"asks you first":"";
    var line=[f.k==="oth"?f.name:"",x.waits?"waits "+x.waits:"",app(x.where),asks].filter(Boolean).join(" · ");
    return{n:String(n),key:x.label||"",title:x.label||"",face:f,line:line,out:x.makes||"",short:x.what||"",
      facts:[["Where",x.where],["Tracker",x.tracker],["Done when",x.done_when]].filter(function(z){return z[1]})}}
  function fromSteps(steps,o){o=o||{};steps=steps||[];
    var P=steps.map(function(x,i){var st=stepOf(x,i+1),W=o.ways?o.ways(i)||[]:[];
      if(W.length){var nx=steps[i+1];
        st.kids=[{n:st.n+".1",key:st.key+":usual",title:"Usually",face:{k:"ag",t:"✦"},line:nx?"carries on to "+(i+2)+" "+(nx.label||""):"ends here",out:"carries on"}]
          .concat(W.map(function(w,j){return{n:st.n+"."+(j+2),key:st.key+":"+(w.label||j),title:w.label||"Another way",face:{k:"ag",t:"✦"},
            line:((w.steps||[]).map(function(s){return s.label}).filter(Boolean).join(" → ")||String(w.ends||""))+(w.back?" · back to "+w.back:"")+(w.count?" · "+w.count:""),
            out:""}}));
        st.out=st.out||W.length+1+" ways"}
      return st});
    var S=o.stages||[];if(S.length<2||P.length<=(o.max||MAX))return P;
    return S.map(function(g,i){var kids=P.slice(g.a,g.b).map(function(k,j){return Object.assign({},k,{n:(i+1)+"."+(j+1),kids:null,nTop:k.n})});
      return{n:String(i+1),key:"stage:"+i,title:g.title||"Stage "+(i+1),face:{k:"ag",t:"✦"},line:kids.map(function(k){return k.title}).join(" → "),
        out:g.achieves||kids.length+" steps",kids:kids}})}
  var MAX=6;
  function count(path){var n=0;(path||[]).forEach(function(s){n+=1+(s.kids||[]).length});return n}
  function find(path,key){var hit=null;(path||[]).forEach(function(s){[s].concat(s.kids||[]).forEach(function(x){if(!hit&&key&&(x.key===key||x.title===key))hit=x})});return hit}
  document.addEventListener("click",function(ev){
    var t=ev.target;if(t.closest&&t.closest("[data-copy],[data-ptab],a,button,[data-pamore],.pa-u,.pa-ex,.pa-o .pa-sw,[contenteditable]"))return;
    var b=t.closest&&t.closest("[data-paopen]");if(!b)return;
    var k=b.getAttribute("data-paopen");state.open[k]=b.getAttribute("aria-expanded")!=="true";
    if(typeof window.render==="function")window.render()});
  document.addEventListener("click",function(ev){var b=ev.target.closest&&ev.target.closest("[data-paview]");if(!b)return;
    view=b.getAttribute("data-paview");try{localStorage.setItem(VK,view)}catch(e){}
    if(typeof window.render==="function")window.render();
    var n=document.querySelector('[data-paview="'+view+'"]');if(n)n.focus({preventScroll:true})});
  document.addEventListener("click",function(ev){var b=ev.target.closest&&ev.target.closest("[data-patr]");if(!b)return;
    var k=b.getAttribute("data-patr");state.open[k]=b.getAttribute("aria-expanded")!=="true";
    if(typeof window.render==="function")window.render()});
  /* a step's links (Path.opened): one open at a time, a second click closes it; a line picked shows its own */
  document.addEventListener("click",function(ev){var b=ev.target.closest&&ev.target.closest("[data-pan],[data-pasel]");if(!b)return;ev.stopPropagation();
    var a=b.getAttribute("data-pan"),s=b.getAttribute("data-pasel"),i;
    if(a!=null){i=a.lastIndexOf("|");var k=a.slice(0,i),id=a.slice(i+1);state.pan[k]=state.pan[k]===id?"":id}
    else{i=s.lastIndexOf("|");state.sel[s.slice(0,i)]=+s.slice(i+1)}
    if(typeof window.render==="function")window.render()},true);
  document.addEventListener("keydown",function(ev){if((ev.key==="Enter"||ev.key===" ")&&ev.target.matches&&ev.target.matches("[data-paopen]")){ev.preventDefault();ev.target.click()}});
  return{list:list,sw:sw,simple:simple,opened:opened,ran:ranOf,state:state,count:count,find:find,before:before,esc:esc,fromSteps:fromSteps,face:faceOf,detail:detail}})();
