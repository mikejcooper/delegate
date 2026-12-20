/* path.js: One Path, drawn one way (Core steps UI). A kind's usual path, a case on it, a workflow's steps and a run
   all come to the board as a Path (scripts/path_model.py: build_workflows.py puts it on each workflow as "path" and
   on each kind as "path") and are drawn here, so they always look the same. Styles in path.css.

   A row: number · face (who moves it: ✦ the agent, You, or someone's initial; ✓ when done) · title and one grey
   line (who · how long · when it applies · whether it asks you; no tags) · the right side (what it makes, "3 steps").
   Clicking a step opens its sub-steps and, under them, "Why it works this way" (what it was built from).

   Path.list(path, o) -> html
     o.id        a key for this list (open steps are remembered per list)
     o.all       every step open (Summary / All)
     o.at        with a case: the number of the step (or sub-step, "2.1") it is on; steps before it are done
     o.closed    with a case: it ended, every step is done
     o.you       with a case: it waits for your yes at o.at (gold)
     o.live      with a case: the sub-step working now ("6.2"): green with LIVE; its parent says "on 6.2"
     o.sw(st)    with a case: the switch html for a step still to come (Handle it | Ask me first), or ""
     o.mark(st)  {call: n, was, wastitle, moved, added, skipped, sugg} its own call's marks on a step, or null
     o.under(st) html under a step's row (what it waits for your yes on, its call's line), or ""
     o.right(st) html for the right side instead of st.out, or null
     o.know      "See them in Knowledge" target: true shows the link (data-ptab="knowledge")
     o.after(st) steps its own call adds after a step: [step], drawn with a dashed teal outline, or []
     o.ask(st)   with a case: "handle" or "ask", how the step is set; the rail stops at the first "ask"
     o.trail(st) with a case: what happened at this step, oldest first: [{at, text, run, details: [[label, value]],
                 quote, files, tone: "fail"}] (Core steps UI 13). An opened step shows it as a dated trail, each line
                 opening to its details and its run (run "memory": seen by memory before any run, no run to open); the usual explainer moves behind "How it usually goes". A done step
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
  var state={open:{}};
  function num(n){return String(n).split(".").map(Number)}
  /* a before b in the path's order: "2" < "2.1" < "2.2" < "3" */
  function before(a,b){var x=num(a),y=num(b);for(var i=0;i<Math.max(x.length,y.length);i++){var p=x[i]==null?-1:x[i],q=y[i]==null?-1:y[i];if(p!==q)return p<q}return false}
  function stOf(st,o){if(o.state){var x=o.state(st);if(x)return x==="you"?"now":x}if(o.closed)return"done";if(!o.at)return"";
    var at=String(o.at),n=String(st.n);
    if(n===at)return"now";
    if(at.indexOf(n+".")===0)return"in";                         /* the parent of the sub-step it is on */
    return before(n,at)?"done":"later"}
  function face(st,s){var f=st.face||{k:"ag",t:"✦"},n=f.k==="ag"?"The agent does this step":f.k==="you"?"You do this step":(f.name||f.t)+" does this step";
    return'<span class="pa-f pa-'+esc(f.k)+'" title="'+esc(n)+'">'+esc(f.t)+(s==="done"?'<i class="pa-ok" aria-label="done">✓</i>':"")+"</span>"}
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
  function explain(st,o){var R=st.why||[],F=st.facts||[],h="";
    if(st.short)h+='<p class="pa-sh">'+md(st.short)+"</p>";
    if(R.length)h+='<ul class="pa-gk">'+R.map(function(r){return goodToKnow(r,o)}).join("")+"</ul>";
    var fl=F.map(function(x){return"<b>"+esc(x[0])+"</b> "+esc(x[1])}),kl=o.know&&R.length?'<span role="button" tabindex="0" class="pa-wk" data-ptab="knowledge">Knowledge \u203a</span>':"";
    if(fl.length||kl)h+='<div class="pa-fx">'+fl.join(" \u00b7 ")+(fl.length&&kl?" \u00b7 ":"")+kl+"</div>";
    return h?'<div class="pa-ex">'+h+"</div>":""}
  function day(t){var m=String(t||"").match(/^(\d{4})-(\d\d)-(\d\d)/);if(!m)return esc(t||"");
    return+m[3]+" "+"Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(" ")[+m[2]-1]}
  function clock(t){var m=String(t||"").match(/T(\d\d:\d\d)/);return m?m[1]:""}
  /* a step that has happened on a case (Core steps UI 13): one dated line per thing that happened, each opening to
     what exactly happened (who, when, the words, what it read) and its run; the usual explainer one click away */
  function trailBox(st,o,T){var key=(o.id||"")+"|"+st.n,last=T.length-1;
    /* a step done before any run recorded it (the case came in past it): say so, never pass the usual off as it */
    var h=!T.length?'<p class="pa-tn">Nothing recorded at this step: '+esc(o.noTrail||"no run has reported what happened here")+".</p>":'<div class="pa-tr">'+T.map(function(x,i){var k=key+"|t"+i,op=!!state.open[k],D=x.details||[],F=x.files||[];
      var has=D.length||x.quote||F.length||x.run&&x.run!=="sample"&&x.run!=="memory",dot="pa-td"+(x.tone==="fail"?" f":i===last?" l":"");
      var line='<span class="pa-tw">'+esc(day(x.at))+'</span><i class="'+dot+'"></i><span class="pa-tt">'+md(x.text)+(x.sample?' <span class="pa-ts" title="A sample line, not from a real run">sample</span>':"")+"</span>";
      if(!has)return'<div class="pa-tl">'+line+"</div>";
      var body=op?'<div class="pa-tb">'+D.map(function(d){return"<div><b>"+esc(d[0])+"</b><span>"+md(d[1])+"</span></div>"}).join("")+
        (x.quote?'<blockquote class="pa-tq">'+esc(x.quote)+"</blockquote>":"")+
        (F.length?'<div class="pa-tf">'+F.map(function(f){return"<span>"+esc(f)+"</span>"}).join("")+"</div>":"")+
        '<div class="pa-tk">'+(clock(x.at)?esc(day(x.at)+", "+clock(x.at)):"")+(x.run&&x.run!=="publish"&&x.run!=="sample"&&x.run!=="memory"?'<button type="button" class="lnk" data-showrun="'+esc(x.run)+'">Open the run \u203a</button>':"")+"</div></div>":"";
      return'<div class="pa-tl'+(op?" open":"")+'"><button type="button" class="pa-th" data-patr="'+esc(k)+'" aria-expanded="'+op+'">'+line+'<span class="pa-tc">'+(op?"\u25be":"\u203a")+"</span></button>"+body+"</div>"}).join("")+"</div>";
    var uk=key+"|usual",uo=!!state.open[uk],ex=explain(st,o);
    if(ex)h+='<button type="button" class="pa-tu" data-patr="'+esc(uk)+'" aria-expanded="'+uo+'">'+(uo?"Hide how it usually goes":"How it usually goes \u203a")+"</button>"+(uo?ex.replace('class="pa-ex"','class="pa-ex pa-ex-u"'):"");
    return'<div class="pa-ex pa-ex-tr">'+h+"</div>"}
  function markTitle(st,m){if(m&&m.wastitle)return'<s class="pa-was">'+esc(m.wastitle)+"</s> → "+esc(st.title);return esc(st.title)}
  function markLine(st,m){if(m&&m.was!=null)return'<s class="pa-was">'+esc(m.was)+'</s> → <span class="pa-now">'+esc(m.now!=null?m.now:st.line)+"</span>";return esc(st.line)}
  function row(st,o,lvl){
    var s=stOf(st,o),key=(o.id||"")+"|"+st.n,kids=st.kids||[],open=key in state.open?!!state.open[key]:!!kids.length&&(o.all||s==="now"||s==="in");
    var m=o.mark?o.mark(st):null,live=o.live&&String(o.live)===String(st.n),T=o.trail?o.trail(st)||[]:[],
      tap=kids.length||(st.why||[]).length||st.short||(st.facts||[]).length||T.length;
    var cls="pa-g"+(lvl?" pa-kid":"")+(s?" pa-"+s:"")+(open?" open":"")+(s==="now"&&(o.you||o.state&&o.state(st)==="you")?" pa-you":"")+(live?" pa-live":"")+(m&&m.added?" pa-add":"")+(m&&m.skipped?" pa-skip":"")+(m?" pa-call":"");
    var right=o.right?o.right(st):null;
    if(right==null){
      if(s==="in"&&o.live&&String(o.live).indexOf(st.n+".")===0)right='<span class="pa-on">on '+esc(o.live)+" ▾</span>";
      else if(s==="now"&&!live&&!o.state)right=o.you?'<span class="pa-here y">waits for your yes</span>':'<span class="pa-here">now</span>';
      else right=esc(st.out||"")}
    /* a case picked (o.trail): the grey line says what happened on it at this step, the newest line, dated on the
       right; a step it passed with nothing recorded says so; a step not reached yet keeps the usual line */
    var cl=T.length?T[T.length-1]:null,line=markLine(st,m);
    if(cl){line='<span class="pa-sc">'+md(cl.text)+(T.length>1?' <i>+'+(T.length-1)+" more</i>":"")+"</span>";
      if(right===esc(st.out||""))right=esc(day(cl.at)+(clock(cl.at)?", "+clock(cl.at):""))}
    else if(o.said&&(cl=o.said(st))&&(cl.text||typeof cl==="string")){line='<span class="pa-sc">'+md(cl.text||cl)+"</span>";
      if(cl.at&&right===esc(st.out||""))right=esc(day(cl.at)+(clock(cl.at)?", "+clock(cl.at):""))}
    else if(o.trail&&s==="done")line='<span class="pa-sn">'+(o._after&&o._after[st.n]?"not needed: it closed before this":o.before||"nothing recorded")+"</span>";
    var tags=(live?'<span class="pa-livep">LIVE</span>':"")+(m&&m.call?'<span class="pa-cc" title="Its own call changed this step">◇ its call'+(m.call>1?" "+m.call:"")+"</span>":"")+(m&&m.moved?'<span class="pa-mv">'+esc(m.moved)+"</span>":"")+(m&&m.added?'<span class="pa-mv">+ added</span>':"");
    var sw=o.sw&&s==="later"?o.sw(st):"";
    var A=o.attr?o.attr(st)||"":"";
    var h='<div class="'+cls+'"'+(tap?' data-paopen="'+esc(key)+'" aria-expanded="'+open+'" role="button" tabindex="0"':"")+'><div class="pa-r'+(A?" pa-tap":"")+'"'+(A?" "+A:"")+'><span class="pa-n">'+esc(st.n)+"</span>"+face(st,s)+
      '<span class="pa-t"><b>'+markTitle(st,m)+tags+'</b><span class="pa-s">'+line+"</span></span>"+
      '<span class="pa-o">'+(sw?sw+(m&&m.sugg?'<span class="pa-sg">◇ suggested</span>':""):right)+"</span>"+(tap||A?'<span class="pa-cv" aria-hidden="true">\u203a</span>':"")+"</div>"+(o.under&&o.under(st)?'<div class="pa-u">'+o.under(st)+"</div>":"")+"</div>";
    /* an opened step is a drawer (Core steps UI 14): its row tinted, what it opened in a white tray inside it */
    if(open&&tap){var ex=T.length||o.trail&&s==="done"?trailBox(st,o,T):explain(st,o);
      h='<div class="pa-dw'+(lvl?" pa-dw-k":"")+'">'+h+ex+(kids.length?'<div class="pa-in">'+kids.map(function(k){return row(k,o,1)}).join("")+"</div>":"")+"</div>"}
    return h}
  function list(path,o){o=o||{};
    /* the purple rail: from where it is, down the steps the agent moves on its own, to the first that asks you */
    var flat=[];(path||[]).forEach(function(st){flat.push(st)});
    /* a closed case: the steps after the last one anything happened at were never needed */
    o._after={};if(o.trail&&o.closed){var li=-1;flat.forEach(function(st,i){if((o.trail(st)||[]).length)li=i});
      if(li>-1)flat.slice(li+1).forEach(function(st){o._after[st.n]=1})}
    var rail={};if(o.at&&!o.closed&&o.sw){var go=false;flat.forEach(function(st){if(String(st.n)===String(o.at).split(".")[0])go=true;else if(go){if(o.ask&&o.ask(st)==="ask")go=false;else rail[st.n]=1}})}
    return'<div class="pa-l">'+(path||[]).map(function(st){return row(st,o,0).replace('class="pa-g',rail[st.n]?'class="pa-rail pa-g':'class="pa-g')+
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
            line:(w.steps||[]).map(function(s){return s.label}).filter(Boolean).join(" → ")||String(w.ends||""),
            out:(w.count?w.count+" · ":"")+(w.back?"back to "+w.back:"ends")}}));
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
  document.addEventListener("click",function(ev){var b=ev.target.closest&&ev.target.closest("[data-patr]");if(!b)return;
    var k=b.getAttribute("data-patr");state.open[k]=b.getAttribute("aria-expanded")!=="true";
    if(typeof window.render==="function")window.render()});
  document.addEventListener("keydown",function(ev){if((ev.key==="Enter"||ev.key===" ")&&ev.target.matches&&ev.target.matches("[data-paopen]")){ev.preventDefault();ev.target.click()}});
  return{list:list,state:state,count:count,find:find,before:before,esc:esc,fromSteps:fromSteps,face:faceOf}})();
