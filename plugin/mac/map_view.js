/* map_view.js: an agent idea's process map drawn like the big map design: the main route's steps as cards down the left,
   a ◆ "Which way?" wherever cases split, each other route as a row of cards to the right ending in where it goes
   back to. Simple shows names; Detail adds who, where, minutes, what each step does, when a route is taken and why
   a step asks you. Reads the routes format from create_process_maps.py ({trigger, routes:[main, ...], gaps}). */
const PM = {detail: false};
try { PM.detail = localStorage.getItem("pm.detail") === "1"; } catch {}

function pmLow(t){ t = String(t || ""); return t.charAt(0).toLowerCase() + t.slice(1); }
function pmApp(w){ return String(w || "").split(/\s*[;,]\s*/).filter(Boolean).slice(0, 3).join(", "); }

function pmCard(st, cls){
  const ask = !!st.check_in, other = st.who === "other";
  const meta = [other ? "someone else" : "Claude", pmApp(st.where), st.minutes ? st.minutes + " min" : ""].filter(Boolean).join(" · ");
  return `<div class="pm-c ${cls}${ask ? " ask" : ""}${other ? " other" : ""}" title="${esc(st.what || "")}">
    <b>${esc(st.label)}</b>
    ${ask ? `<i class="pm-ask">● asks you</i>` : ""}
    ${PM.detail ? `<span class="pm-m">${esc(meta)}</span><span class="pm-w">${esc(st.what || "")}</span>` : ""}</div>`;
}

function pmHTML(m, n){
  const [main, ...rest] = m.routes || [];
  if (!main) return "";
  const steps = main.steps || [], idx = l => steps.findIndex(s => s.label === l);
  const at = {};                                   // main step index (-1 = before step 1) -> routes splitting after it
  const order = {seen: 0, possible: 1, assumed: 2};
  rest.slice().sort((a, b) => (order[a.kind] ?? 3) - (order[b.kind] ?? 3) || (b.seen_in || []).length - (a.seen_in || []).length)
    .forEach(r => { let i = r.from === "start" ? -1 : idx(r.from); if (r.from !== "start" && i < 0) i = steps.length - 1; (at[i] = at[i] || []).push(r); });
  const joins = {};
  rest.forEach(r => { const j = idx(r.rejoins); if (j >= 0) joins[j] = (joins[j] || 0) + 1; });
  const asks = (main.steps || []).concat(...rest.map(r => r.steps || [])).filter(s => s.check_in).length;
  const t = m.trigger || {};
  const routeRow = r => {
    const kind = r.kind || "assumed", j = idx(r.rejoins);
    const back = j >= 0 ? `↩ back to ${j + 1}${PM.detail ? " " + esc(r.rejoins) : ""}` : `■ ${PM.detail && r.ends ? esc(String(r.ends).split(/[.;]/)[0]) : "ends"}`;
    const tag = kind === "seen" ? `${(r.seen_in || []).length} of ${n}` : kind;
    const cards = (r.steps || []).map(s => pmCard(s, "r")).join(`<span class="pm-ar" aria-hidden="true">→</span>`);
    return `<div class="pm-rr ${kind}">
      <div class="pm-rn"><b>If ${esc(pmLow(r.label))}</b><span class="pm-tag">${esc(tag)}</span>
        ${PM.detail && r.when ? `<span class="pm-when">${esc(r.when)}</span>` : ""}
        ${PM.detail && r.basis && kind !== "seen" ? `<span class="pm-basis">${esc(r.basis)}</span>` : ""}</div>
      <div class="pm-steps">${cards}<span class="pm-ar" aria-hidden="true">→</span><span class="pm-back">${back}</span></div></div>`;
  };
  const split = (i, rs) => `<div class="pm-row"><div class="pm-rail"><span class="pm-ln"></span><span class="pm-dia" title="Which way?"></span><span class="pm-hook"></span></div>
    <div class="pm-grp"><div class="pm-gh">Which way? Usually on to ${i + 1 < steps.length ? esc(steps[i + 1].label) : "the end"}${rs.length > 1 ? `, or one of ${rs.length} other ways` : ", or"}:</div>${rs.map(routeRow).join("")}</div></div>`;
  const stepRow = (st, i) => `<div class="pm-row"><div class="pm-rail"><span class="pm-ln"></span>
      <div class="pm-s${st.check_in ? " ask" : ""}${st.who === "other" ? " other" : ""}${joins[i] ? " join" : ""}" title="${esc(st.what || "")}">
        <div class="pm-sh"><span class="pm-n">${i + 1}</span><b>${esc(st.label)}</b></div>
        ${st.check_in ? `<i class="pm-ask">● asks you</i>` : ""}
        ${PM.detail ? `<span class="pm-m">${esc([st.who === "other" ? "someone else" : "Claude", pmApp(st.where), st.minutes ? st.minutes + " min" : ""].filter(Boolean).join(" · "))}</span><span class="pm-w">${esc(st.what || "")}</span>` : ""}
        ${joins[i] ? `<span class="pm-j">← ${joins[i]} route${joins[i] > 1 ? "s" : ""} come back here</span>` : ""}
      </div></div><div></div></div>`;
  let body = `<div class="pm-row"><div class="pm-rail first"><span class="pm-ln"></span>
      <div class="pm-s trig"><div class="pm-sh"><span class="pm-n">▶</span><b>${esc(t.label || "Starts")}</b></div>${PM.detail ? `<span class="pm-w">${esc(t.what || "")}</span>` : `<span class="pm-m">${esc(pmApp(t.where))}</span>`}</div></div><div></div></div>`;
  if (at[-1]) body += split(-1, at[-1]);
  steps.forEach((st, i) => { body += stepRow(st, i); if (at[i]) body += split(i, at[i]); });
  body += `<div class="pm-row"><div class="pm-rail last"><span class="pm-ln"></span><div class="pm-s end">■ ${esc(String(main.ends || "Done").split(/[.;]/)[0])}</div></div><div></div></div>`;
  const cnt = k => rest.filter(r => r.kind === k).length;
  return `<div class="pm" data-pm="1">
    <div class="pm-head"><div><b>Process map</b> <span>${steps.length} steps every case shares · ${rest.length} other routes (${cnt("seen")} seen, ${cnt("possible")} possible, ${cnt("assumed")} assumed) · from ${n} cases · Claude asks you in ${asks} places</span></div>
      <div class="pm-seg" role="group" aria-label="How much to show"><button type="button" data-pmd="0" class="${PM.detail ? "" : "on"}">Simple</button><button type="button" data-pmd="1" class="${PM.detail ? "on" : ""}">Detail</button></div></div>
    ${body}
    ${PM.detail && (m.gaps || []).length ? `<div class="pm-q"><b>Open questions before Claude takes this on</b><ul>${m.gaps.map(g => `<li>${esc(g)}</li>`).join("")}</ul></div>` : ""}
    ${(m.not_covered || []).length ? `<div class="pm-q" style="color:#B91C1C">Cases on no route: ${esc(m.not_covered.join(", "))}</div>` : ""}
    <div class="pm-key"><span><i class="k-ask"></i>asks you first</span><span><i class="k-other"></i>someone else does it</span><span><i class="k-seen"></i>seen</span><span><i class="k-pos"></i>possible</span><span><i class="k-ass"></i>assumed</span><span>hover a step for what it does</span></div>
  </div>`;
}

// Simple / Detail: one setting for every map on the page; the page redraws through the callback it registers
document.addEventListener("click", ev => {
  const b = ev.target.closest && ev.target.closest(".pm [data-pmd]");
  if (!b) return;
  PM.detail = b.dataset.pmd === "1";
  try { localStorage.setItem("pm.detail", PM.detail ? "1" : "0"); } catch {}
  if (PM.redraw) PM.redraw();
});
