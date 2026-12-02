/* steps_view.js: draws an agent idea's process map, or a case's prediction, with the Delegate app's steps UI
   (vendor/delegate/steps.js + steps.css, copied unchanged), so it reads like a Delegate workflow:
   numbered steps, what each makes on the right, a ◆ decision where routes split, the steps on one answer
   tucked under it ("only if …"), Simple / Details, and a click opening the step's Logic panel.

   flow = {title, line, trigger:{title, tip, out}, main:[step], end, routes:[route]}
   step = {label, what, where, who:"claude|other", minutes, check_in, why, right, extra, facts, logic}
   route = {label, kind:"seen|possible|assumed", tag, from (main step label | "start" | "now"), rejoins (label | "ends"),
            ends, basis, steps:[step]} */
const SV = {flows: {}, state: {}};

function svState(id){
  return SV.state[id] || (SV.state[id] = {stage: {}, cfold: {}, kids: {}, detail: Steps.loadDetail(), open: {}, rule: {}});
}
const svLow = t => { t = String(t || ""); return t.charAt(0).toLowerCase() + t.slice(1); };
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

function svHTML(flow, id){
  SV.flows[id] = flow;
  const S = svState(id), items = svItems(flow, id);
  const t = flow.trigger;
  const body = Steps.calm(items, {state: S, prefix: id + ":", mode: "plan", detail: !!S.detail, numbered: true,
    trig: t ? {icon: "▶", title: t.title, tip: t.tip, out: t.out} : null});
  return `<div class="sv" data-sv="${esc(id)}"><div class="fl-card"><div class="fl-ch"><span><b class="sv-t">${esc(flow.title || "Steps")}</b> ${esc(flow.line || "")}</span>
    <span class="fl-tools">${Steps.switchHtml(S.detail)}</span></div><div class="fl-flow fl-calm">${body}</div></div></div>`;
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
  const b = ev.target.closest("[data-stepkey],[data-iclose],[data-rule],[data-detail],[data-cfold],[data-ckids]");
  if (!b) return;
  if (b.dataset.iclose) S.open[b.dataset.iclose] = false;
  else if (b.dataset.rule) S.rule[b.dataset.rule] = !S.rule[b.dataset.rule];
  else if (b.dataset.stepkey) S.open[b.dataset.stepkey] = !S.open[b.dataset.stepkey];
  else if (!Steps.click(b, S, id + ":", [])) return;
  if (b.dataset.detail) Object.values(SV.state).forEach(s => { s.detail = S.detail; });     // one Details setting, as in Delegate
  ev.preventDefault();
  if (b.dataset.detail) Object.keys(SV.flows).forEach(svRedraw); else svRedraw(id);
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
