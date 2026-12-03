/* steps_view.js: draws an agent idea's process map, or a case's prediction, with the Delegate app's steps UI
   (vendor/delegate/steps.js + steps.css, copied unchanged), so it reads like a Delegate workflow:
   numbered steps, what each makes on the right, a ◆ decision where routes split, the steps on one answer
   tucked under it ("only if …"), and a click opening the step's Logic panel. With stages, the steps sit in them;
   Summary / Main points / Everything shows just the stages, every step, or every step in full.

   flow = {title, line, trigger:{title, tip, out}, main:[step], end, routes:[route],
           stages:[{title, first (a main step's label), achieves}], io:{in:{title, where, what}, ends:[{text, count}]}}
   step = {label, what, where, who:"claude|other", minutes, check_in, why, right, extra, facts, logic}
   route = {label, kind:"seen|possible|assumed", tag, from (main step label | "start" | "now"), rejoins (label | "ends"),
            ends, basis, steps:[step]} */
const SV = {flows: {}, state: {}};

function svState(id){
  return SV.state[id] || (SV.state[id] = {stage: {}, cfold: {}, kids: {}, detail: Steps.loadDetail(), open: {}, rule: {}});
}
const svLow = t => { t = String(t || ""); return /^[A-Z]{2}/.test(t) ? t : t.charAt(0).toLowerCase() + t.slice(1); };   // keeps "MFA", "CRM"
const svApp = w => String(w || "").trim().split(/[\s·(,\/;:]/)[0].slice(0, 16);

function svItems(flow, id){
  const S = svState(id), items = [], main = flow.main || [], routes = flow.routes || [];
  const num = {};                                          // main step label -> its number on the page
  const at = lab => { const i = main.findIndex(s => s.label === lab); return i; };
  // where each route splits off: after a main step (its index), or -1 before the first step
  const splitAt = r => r.from === "start" || r.from === "now" || !r.from ? -1 : at(r.from);
  const routesAfter = i => routes.filter(r => (splitAt(r) === i) || (i === main.length - 1 && splitAt(r) < -1));
  const row = (key, st, more) => {
    const open = !!S.open[key], ck = !!st.check_in, other = st.who === "other";
    const right = st.right != null ? st.right : ck ? "asks you first" : other ? "waits" + (st.when ? " · " + st.when : "") : svApp(st.where);
    const x = Object.assign({kind: "row", key, title: st.label, tip: st.what || "", makes: right, open,
      status: ck ? "needs_user" : "",
      desc: st.what || "",
      facts: (st.facts || [["", "", st.who === "other" ? "someone else does it" : "Claude"], ["", "in ", st.where || ""],
                            ["", "", st.minutes ? "~" + st.minutes + " min" : ""], ["", "", ck ? "⏸ " + (st.why || "asks you first") : ""]])}, more || {});
    if (open) x.insp = Steps.inspector({key, tabs: ["logic"], logic: Object.assign({
      q: st.what || st.label,
      rule: ck ? "Stops and asks you first" + (st.why ? ": " + st.why : ".") : other ? "Someone else does this; Claude waits and chases." : "Claude does this without asking: approving the plan covers it.",
      ruleText: st.ruleText || "", ruleOpen: !!S.rule[key]}, st.logic || {})});
    return x;
  };
  const decision = (i, rs) => {
    const key = id + ":d" + i, open = !!S.open[key], next = main[i + 1];
    const opts = [{w: "Usually", t: next ? "carry on to " + svLow(next.label) : "the case ends"}]
      .concat(rs.map(r => ({w: "If " + svLow(r.label), t: (r.steps || []).map(s => svLow(s.label)).join(", then ") || "a different route"})));
    const x = {kind: "row", n: "↳", key, type: "dec", tagKind: "dec", right: opts.length + " ways", title: i < 0 ? "Which kind of case is it?" : "Which way does it go?", nAnswers: opts.length, open,
      tip: opts.map(o => o.w + " → " + o.t).join(" · "),
      desc: "Usually carries on; otherwise " + rs.map(r => svLow(r.label)).join(", ") + ". Open it for where each goes."};
    if (open) x.insp = Steps.inspector({key, tabs: ["logic"], logic: {q: x.title, opts}});
    return x;
  };
  // a route is one line under its decision (not numbered: only the main route is); a click shows its steps under it
  const KIND = {read: "read", write: "act", decide: "dec", wait: "next"};
  const routeRows = (r, ri) => {
    const mark = r.kind === "assumed" ? "guess" : r.kind === "possible" ? "ask" : "";
    const markTip = r.markTip != null ? r.markTip : r.kind === "assumed" ? "Assumed: nothing in the record shows it" + (r.basis ? ". " + r.basis : "")
      : r.kind === "possible" ? "Possible: the record points to it" + (r.basis ? ". " + r.basis : "") : "";
    const steps = r.steps || [], key = id + ":r" + ri, open = !!S.open[key];
    const back = r.rejoins && r.rejoins !== "ends" && at(r.rejoins) >= 0, asks = steps.filter(st => st.check_in).length;
    items.push({kind: "row", n: "↳", key, open, tagKind: "route", mark, markTip, title: "If " + svLow(r.label),
      tip: (r.when ? "Goes this way when " + svLow(r.when) + ". " : "") + (back ? "Then back to “" + r.rejoins + "”." : "Then the case ends."),
      right: `${r.tag ? r.tag + " · " : ""}${steps.length} step${steps.length === 1 ? "" : "s"}${back ? "" : " · ends"} ${open ? "▾" : "›"}`});
    if (open) steps.forEach((st, si) => {
      const x = row(id + ":rs" + ri + ":" + si, Object.assign({}, st, {
        ruleText: (r.tag ? r.tag + ". " : "") + (r.when ? "Goes this way when " + svLow(r.when) + ". " : "") + (r.basis ? r.basis : "")}));
      items.push(Object.assign(x, {n: "↳", tagKind: st.check_in ? "need" : KIND[st.does] || (st.who === "other" ? "next" : "act"), right: x.makes}));
    });
  };
  const fork = i => {
    const rs = routesAfter(i);
    if (!rs.length) return;
    const d = decision(i, rs);
    items.push(d);
    rs.forEach(r => routeRows(r, routes.indexOf(r)));
  };
  fork(-1);
  main.forEach((st, i) => { num[st.label] = i + 1; items.push(row(id + ":m" + i, st)); fork(i); });
  if (flow.end) items.push({kind: "row", n: "↳", key: id + ":end", tagKind: "check", title: flow.end, right: ""});
  return items;
}

// the three ways to read it: just the stages (each opens on a click), every step, or every step in full
const SV_LEVELS = [["overview", "Summary"], ["steps", "Main points"], ["full", "Everything"]];
const svLevel = () => { try { const v = localStorage.getItem("sv.level"); return SV_LEVELS.some(l => l[0] === v) ? v : "overview"; } catch (e) { return "overview"; } };
// one level for every steps view, kept for next time
function svSetLevel(k){
  try { localStorage.setItem("sv.level", k); } catch (e) {}
  Object.values(SV.state).forEach(s => { s.level = k; });
}
// the level control: signal bars that fill as it shows more. A page that shows it in its own header sets flow.noSeg.
function svSeg(level){
  return `<span class="sv-lvl" role="radiogroup" aria-label="How much detail to show">${SV_LEVELS.map(([k, l], i) =>
    `<button type="button" role="radio" data-svlvl="${k}" aria-checked="${k === level}" class="${k === level ? "on" : ""}"><i class="sv-bars" aria-hidden="true">${[0, 1, 2].map(b => `<b class="${b <= i ? "f" : ""}"></b>`).join("")}</i>${l}</button>`).join("")}</span>`;
}

function svHTML(flow, id){
  SV.flows[id] = flow;
  const S = svState(id), level = S.level || (S.level = svLevel()), main = flow.main || [];
  S.detail = level === "full";
  let items = svItems(flow, id);
  // stages (from the map step): each starts on a main step; the decisions and other ways after it stay in it
  const stages = (flow.stages || []).map((st, i) => Object.assign({key: "s" + i}, st)).filter(st => main.some(m => m.label === st.first));
  const ways = {};
  if (stages.length) {
    let cur = null;
    items.forEach(x => {
      const m = /:m(\d+)$/.exec(x.key || ""), st = m && stages.find(z => z.first === (main[+m[1]] || {}).label);
      if (st) { x.stage = st.key; cur = st.key; }
      if (m && x.right == null) x.right = x.makes;               // inside a stage a step's line still says where it happens
      if (x.tagKind === "route") { const k = cur || stages[0].key; ways[k] = (ways[k] || 0) + 1; }
    });
    if (!S.stagesSet || S.stagesSet !== level) {                     // a level sets every stage open or shut; clicks then change one
      stages.forEach(st => { S.stage[id + ":" + st.key] = level !== "overview"; });
      S.stagesSet = level;
    }
  }
  if (flow.io) items = items.filter(x => !String(x.key || "").endsWith(":end"));
  const t = flow.trigger;
  // a page can draw its own list for the levels past Summary (flow.list(level)); Summary is always the stages
  const body = flow.list && level !== "overview" ? flow.list(level) : Steps.calm(items, {state: S, prefix: id + ":", mode: "plan", detail: S.detail, numbered: true,
    trig: t && !flow.io ? {icon: "▶", title: t.title, tip: t.tip, out: t.out} : null,
    stages: stages.length ? stages.map(st => ({key: st.key, title: st.title, tip: st.tip || ""})) : null,
    info: (k, rows) => {
      const st = stages.find(z => z.key === k) || {}, n = rows.filter(r => /:m\d+$/.test(r.key || "")).length, w = ways[k] || 0;
      return {out: level === "overview" && st.achieves ? st.achieves : `${n} step${n === 1 ? "" : "s"}${w ? ` · +${w} other way${w === 1 ? "" : "s"}` : ""}`};
    }});
  const seg = flow.noSeg ? "" : svSeg(level);
  const io = flow.io, ends = io ? io.ends || [] : [];
  const inBox = io ? `<div class="sv-io sv-in"><span class="sv-iok">GOES IN</span><b>${esc(io.in.title)}</b><span class="sv-iow">${esc(io.in.where || "")}</span>
    ${level !== "overview" && io.in.what ? `<p>${esc(io.in.what)}</p>` : ""}</div>` : "";
  const more = ends.length - 1, moreTxt = `+${more} other ending${more === 1 ? "" : "s"}`;
  const outBox = io && ends.length && flow.endsOne ? `<div class="sv-io sv-out"><span class="sv-iok">COMES OUT</span><b>${esc(ends[0].text)}</b><span class="sv-iow">${esc(ends[0].count || "")}${more
      ? level === "overview" ? ` · <button type="button" class="sv-more" data-svlvl="steps">${moreTxt} ›</button>` : ` · ${moreTxt}` : ""}</span></div>`
    : io && ends.length ? `<div class="sv-io sv-out"><span class="sv-iok">COMES OUT</span>${level === "overview"
    ? `<b>${esc(ends[0].text)}</b><span class="sv-iow">${esc(ends[0].count || "")}</span>${ends.length > 1 ? `<p><button type="button" class="sv-more" data-svlvl="steps">+ ${ends.length - 1} other way${ends.length > 2 ? "s" : ""} it can end ›</button></p>` : ""}`
    : `<ul>${ends.map((e, i) => `<li class="${i ? "" : "main"}"><span>${esc(e.text)}</span><em>${esc(e.count || "")}</em></li>`).join("")}</ul>`}</div>` : "";
  return `<div class="sv" data-sv="${esc(id)}"><div class="fl-card"><div class="fl-ch"><span><b class="sv-t">${esc(flow.title || "Steps")}</b> ${esc(flow.line || "")}</span>
    <span class="fl-tools">${seg}</span></div>${inBox}<div class="fl-flow fl-calm">${body}</div>${outBox}</div></div>`;
}

function svRedraw(id){
  const el = document.querySelector(`.sv[data-sv="${CSS.escape(id)}"]`);
  if (el && SV.flows[id]) el.outerHTML = svHTML(SV.flows[id], id);
}

// one click handler for every steps view on the page
document.addEventListener("click", ev => {
  const host = ev.target.closest && ev.target.closest(".sv[data-sv]");
  if (!host) return;
  const id = host.dataset.sv, S = svState(id);
  const b = ev.target.closest("[data-stepkey],[data-iclose],[data-rule],[data-detail],[data-cfold],[data-ckids],[data-stage],[data-svlvl]");
  if (!b) return;
  if (b.dataset.svlvl) {                                    // a page that shows more than the steps redraws itself
    svSetLevel(b.dataset.svlvl); ev.preventDefault();
    if (typeof window.svOnLevel === "function") window.svOnLevel(); else Object.keys(SV.flows).forEach(svRedraw);
    return;
  }
  if (b.dataset.iclose) S.open[b.dataset.iclose] = false;
  else if (b.dataset.rule) S.rule[b.dataset.rule] = !S.rule[b.dataset.rule];
  else if (b.dataset.stepkey) S.open[b.dataset.stepkey] = !S.open[b.dataset.stepkey];
  else if (!Steps.click(b, S, id + ":", [])) return;
  ev.preventDefault();
  svRedraw(id);
});
document.addEventListener("keydown", ev => {
  if ((ev.key === "Enter" || ev.key === " ") && ev.target.matches && ev.target.matches(".sv [data-stepkey]")) { ev.preventDefault(); ev.target.click(); }
});

/* ---- adapters: a process map, and a case's prediction */
function svFromMap(m, n){
  const [main, ...rest] = m.routes || [];
  if (!main) return null;
  const cnt = k => rest.filter(r => r.kind === k).length, t = m.trigger || {};
  const order = {seen: 0, possible: 1, assumed: 2};
  return {
    title: "Process map", line: `${(main.steps || []).length} steps · ${rest.length} other routes (${cnt("seen")} seen, ${cnt("possible")} possible, ${cnt("assumed")} assumed) · from ${n} cases`,
    trigger: {title: t.label || "Starts", tip: t.what || "", out: svApp(t.where)},
    main: (main.steps || []).map(s => Object.assign({}, s, {ruleText: `Main route: followed by ${(main.seen_in || []).length} of ${n} cases.`})),
    end: main.ends ? "Ends: " + svLow(String(main.ends).split(/[.;]/)[0]) : "",
    stages: m.stages || [],
    io: {in: {title: t.label || "Starts", where: svApp(t.where), what: t.what || ""},
         ends: [main].concat(rest.filter(r => r.rejoins === "ends" && r.ends)).filter(r => r.ends).map(r => ({
           text: String(r.ends).replace(/\.$/, ""), count: r.kind === "seen" || r === main ? `${(r.seen_in || []).length} of ${n} cases` : r.kind}))},
    routes: rest.slice().sort((a, b) => (order[a.kind] ?? 3) - (order[b.kind] ?? 3)).map(r => Object.assign({}, r, {
      tag: r.kind === "seen" ? `seen in ${(r.seen_in || []).length} of ${n}` : r.kind}))};
}
function svFromPrediction(p){
  const sc = p.score || {}, got = Object.fromEntries((sc.predicted || []).map(x => [x.label, x]));
  const MK = {yes: "✓ happened", partly: "◐ partly", no: "✗ didn't happen", "not yet": "… not yet"};
  const asks = (p.likely || []).filter(s => s.check_in).length;
  const done = o => (sc.actual || []).some(a => a.where_predicted === "in other ways" && String(a.matched || "").toLowerCase().includes(String(o.label).toLowerCase()));
  return {
    title: "What happens next", line: `${(p.likely || []).length} steps · asks you ${asks === 1 ? "once" : asks + " times"} · ${(p.other_ways || []).length} other ways · confidence ${p.confidence || "?"}`,
    trigger: {title: "Where the case stands", tip: p.confidence_why || "", out: "as of " + (p.asof || "")},
    main: (p.likely || []).map(s => {
      const r = got[s.label], mk = r && MK[String(r.happened).toLowerCase()];
      return Object.assign({}, s, {right: mk || (s.check_in ? "asks you first" : s.who === "other" ? "waits · " + (s.when || "") : s.when || ""),
        ruleText: r ? (mk || "") + ": " + (r.evidence || "") : ""});
    }),
    end: "Case closed",
    routes: (p.other_ways || []).map(o => ({label: o.label, kind: o.likelihood === "unlikely" ? "assumed" : o.likelihood === "possible" ? "possible" : "seen",
      when: o.if, from: o.after, rejoins: o.rejoins, markTip: (o.likelihood || "") + ": " + (o.if || ""), tag: (o.likelihood || "") + (done(o) ? " · ✓ happened" : ""), basis: o.if,
      steps: (o.steps || []).map(s => Object.assign({}, s, {right: s.check_in ? "asks you first" : s.who === "other" ? "waits" : ""}))}))};
}
