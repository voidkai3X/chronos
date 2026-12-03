// CHRONOS Strategy Lab: Strategy Builder (IF/THEN rules, confirm, test, save) and Edge Discovery (combinations).
(() => {
"use strict";
const $ = id => document.getElementById(id);
const esc = s => String(s == null ? "" : s).replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const num = (x, d = 2) => x == null || isNaN(x) ? "-" : Number(x).toFixed(d);
const sR = x => x == null ? "-" : (x > 0 ? "+" : "") + Number(x).toFixed(3) + "R";
const pct = x => x == null ? "-" : (x * 100).toFixed(1) + "%";
const cls = x => x > 0 ? "pos" : x < 0 ? "neg" : "";
const wat = ms => ms ? new Date(ms).toLocaleString("en-GB", { day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit", timeZone: "Africa/Lagos" }) + " WAT" : "-";
const day = ms => ms ? new Date(ms).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric", timeZone: "Africa/Lagos" }) : "-";
const pf = r => r.profit_factor_infinite ? "no losses" : num(r.profit_factor);

let cat = null, byId = {}, side = "long", topJoin = "and", tab = "build", confirmed = null, lastBuild = null, editingId = null;
let groups = [{ join: "and", conds: [{ id: "liquidity_sweep", params: {} }] }];
const discPick = new Set(["liquidity_sweep", "rsi_cross", "supertrend_dir", "htf_trend"]);

async function api(method, url, body) {
  const h = {};
  if (body !== undefined) h["Content-Type"] = "application/json";
  const st = window.CHRONOS_AUTH || {};
  if (method !== "GET" && st.csrf) h["X-CSRF-Token"] = st.csrf;
  let r;
  try { r = await fetch(url, { method, headers: h, credentials: "same-origin", cache: "no-store", body: body !== undefined ? JSON.stringify(body) : undefined }); }
  catch (e) { throw new Error("Could not reach Chronos Edge. Check your connection and try again."); }
  const j = await r.json().catch(() => ({ error: "The server returned an invalid response (" + r.status + ")." }));
  if (!r.ok) throw new Error(j.error || ("HTTP " + r.status));
  return j;
}

// ---------------------------------------------------------------- shared settings
function common() {
  return { market: $("lab-market").value.trim(), side, tf: $("lab-tf").value, days: +$("lab-days").value, rr: +$("lab-rr").value,
    max_hold: $("lab-hold").value, slippage: $("lab-slip").value === "" ? 1 : +$("lab-slip").value, slippage_unit: "bps" };
}
function stop() { return { type: $("lab-stop").value, mult: +$("lab-stop-m").value }; }
function syncStop() {
  if (!cat) return;
  const s = cat.stops[$("lab-stop").value];
  $("lab-stop-m").min = s.mult.lo; $("lab-stop-m").max = s.mult.hi;
  $("lab-stop-u").textContent = s.mult.label;
  $("lab-stop-help").textContent = s.text.replace("{mult}", $("lab-stop-m").value || s.mult.default)
    .replace("{dir}", side === "long" ? "below" : "above").replace("{ext}", side === "long" ? "low" : "high");
  $("lab-then").textContent = `Enter ${side.toUpperCase()} at market when the signal candle closes. ${$("lab-stop-help").textContent} One take-profit at ${$("lab-rr").value || 2}R for the whole position. No partial exits.`;
}
function invalidate() {
  confirmed = null; $("lab-confirm").hidden = true; $("lab-ok").checked = false; $("lab-run").disabled = true;
  syncStop();
}

// ---------------------------------------------------------------- builder UI
function ruleText(id, params) {
  const c = byId[id]; if (!c) return "";
  const p = {}; Object.entries(c.params).forEach(([k, v]) => { p[k] = params[k] != null && params[k] !== "" ? params[k] : v.default; });
  if (p.level != null) p.mirror = +(100 - p.level).toFixed(6);
  let t = (side === "long" ? c.rule : c.rule_short).replace(/\{(\w+)\}/g, (_, k) => p[k]);
  if (c.kind === "event" && p.within > 1) t += ` Counts as true on that candle and the next ${p.within - 1}.`;
  return t;
}
function condOptions(sel) {
  return cat.groups.map(g => `<optgroup label="${esc(g.group)}">${g.items.map(i => `<option value="${i.id}" ${i.id === sel ? "selected" : ""}>${esc(i.label)}${i.kind === "state" ? " (state)" : ""}</option>`).join("")}</optgroup>`).join("");
}
function total() { return groups.reduce((n, g) => n + g.conds.length, 0); }
function drawGroups() {
  $("lab-topjoin-wrap").hidden = groups.length < 2;
  $("lab-groups").innerHTML = groups.map((g, gi) => `
    <div class="lab-group" data-g="${gi}">
      <div class="lab-group-h">
        <b>${groups.length > 1 ? "Group " + (gi + 1) : "Conditions"}</b>
        <div class="toggle seg sm" role="group" aria-label="Join inside this group" ${g.conds.length < 2 ? "hidden" : ""}>
          <button type="button" data-gj="and" class="${g.join === "and" ? "on" : ""}" aria-pressed="${g.join === "and"}">All (AND)</button>
          <button type="button" data-gj="or" class="${g.join === "or" ? "on" : ""}" aria-pressed="${g.join === "or"}">Any (OR)</button></div>
        ${groups.length > 1 ? `<button type="button" class="btn-ghost sm" data-rmg="${gi}">Remove group</button>` : ""}
      </div>
      ${g.conds.map((c, ci) => {
        const spec = byId[c.id];
        return `<div class="lab-cond" data-c="${ci}">
          ${ci ? `<div class="lab-joinword">${g.join === "and" ? "AND" : "OR"}</div>` : ""}
          <div class="lab-cond-top"><div class="sel"><select data-cid aria-label="Condition">${condOptions(c.id)}</select></div>
            <button type="button" class="btn-ghost sm" data-rmc="${ci}" ${total() < 2 ? "disabled" : ""} aria-label="Remove condition">Remove</button></div>
          <div class="lab-params">${Object.entries(spec.params).map(([k, ps]) => `<label><span>${esc(ps.label)}</span>
            <input type="number" data-k="${k}" min="${ps.lo}" max="${ps.hi}" step="${ps.integer ? 1 : "any"}" inputmode="decimal" value="${c.params[k] != null ? c.params[k] : ps.default}"></label>`).join("")}</div>
          <p class="help lab-rule"><span class="lab-kind k-${spec.kind}">${spec.kind === "event" ? "Event" : "State"}</span> ${esc(ruleText(c.id, c.params))}</p>
        </div>`;
      }).join("")}
      <button type="button" class="btn-ghost sm" data-addc="${gi}" ${total() >= cat.max_conditions ? "disabled" : ""}>Add a condition${groups.length > 1 ? " to this group" : ""}</button>
    </div>`).join(groups.length > 1 ? `<div class="lab-joinword big">${topJoin === "and" ? "AND" : "OR"}</div>` : "");
  $("lab-add-group").disabled = groups.length >= cat.max_groups || total() >= cat.max_conditions;
  $("lab-count").textContent = `${total()} of ${cat.max_conditions} conditions`;
}
$("lab-groups").addEventListener("change", e => {
  const gEl = e.target.closest(".lab-group"), cEl = e.target.closest(".lab-cond"); if (!gEl || !cEl) return;
  const c = groups[+gEl.dataset.g].conds[+cEl.dataset.c];
  if (e.target.matches("select[data-cid]")) { c.id = e.target.value; c.params = {}; drawGroups(); }
  invalidate();
});
$("lab-groups").addEventListener("input", e => {
  const gEl = e.target.closest(".lab-group"), cEl = e.target.closest(".lab-cond"); if (!gEl || !cEl || !e.target.dataset.k) return;
  const c = groups[+gEl.dataset.g].conds[+cEl.dataset.c];
  c.params[e.target.dataset.k] = e.target.value === "" ? null : +e.target.value;
  cEl.querySelector(".lab-rule").innerHTML = `<span class="lab-kind k-${byId[c.id].kind}">${byId[c.id].kind === "event" ? "Event" : "State"}</span> ${esc(ruleText(c.id, c.params))}`;
  invalidate();
});
$("lab-groups").addEventListener("click", e => {
  const b = e.target.closest("button"); if (!b) return;
  const gEl = b.closest(".lab-group"); const gi = gEl ? +gEl.dataset.g : -1;
  if (b.dataset.gj) groups[gi].join = b.dataset.gj;
  else if (b.dataset.rmg != null) groups.splice(+b.dataset.rmg, 1);
  else if (b.dataset.rmc != null) { groups[gi].conds.splice(+b.dataset.rmc, 1); if (!groups[gi].conds.length) groups.splice(gi, 1); }
  else if (b.dataset.addc != null) groups[gi].conds.push({ id: "rsi_side", params: {} });
  else return;
  drawGroups(); invalidate();
});
$("lab-add-group").addEventListener("click", () => { groups.push({ join: "or", conds: [{ id: "macd_cross", params: {} }] }); drawGroups(); invalidate(); });
$("lab-topjoin").addEventListener("click", e => {
  const b = e.target.closest("button[data-j]"); if (!b) return;
  topJoin = b.dataset.j;
  $("lab-topjoin").querySelectorAll("button").forEach(x => { x.classList.toggle("on", x === b); x.setAttribute("aria-pressed", String(x === b)); });
  drawGroups(); invalidate();
});
function cleanParams(c) {
  const out = {};
  Object.entries(c.params).forEach(([k, v]) => { if (v != null && v !== "" && !isNaN(v)) out[k] = v; });
  return { id: c.id, params: out };
}
function rules() {
  const items = groups.map(g => g.conds.length === 1 ? cleanParams(g.conds[0]) : { join: g.join, items: g.conds.map(cleanParams) });
  if (groups.length === 1 && groups[0].conds.length > 1) return { join: groups[0].join, items: groups[0].conds.map(cleanParams), stop: stop() };
  return { join: topJoin, items, stop: stop() };
}
function loadRules(r) {
  topJoin = r.join || "and";
  const isGroup = it => it && it.items;
  if (!r.items.some(isGroup)) groups = [{ join: r.join, conds: r.items.map(c => ({ id: c.id, params: Object.assign({}, c.params) })) }];
  else groups = r.items.map(it => isGroup(it) ? { join: it.join, conds: it.items.map(c => ({ id: c.id, params: Object.assign({}, c.params) })) } : { join: "and", conds: [{ id: it.id, params: Object.assign({}, it.params) }] });
  $("lab-topjoin").querySelectorAll("button").forEach(x => { const on = x.dataset.j === topJoin; x.classList.toggle("on", on); x.setAttribute("aria-pressed", String(on)); });
  if (r.stop) { $("lab-stop").value = r.stop.type; $("lab-stop-m").value = r.stop.mult; }
}

// ---------------------------------------------------------------- confirm, run, save
function showErr(id, msg) { $(id).textContent = msg || ""; $(id).hidden = !msg; }
$("lab-describe").addEventListener("click", async () => {
  showErr("lab-err", "");
  const body = Object.assign(common(), { rules: rules(), check_market: $("lab-check").value.trim() });
  const b = $("lab-describe"); b.disabled = true;
  try {
    const j = await api("POST", "/api/lab/describe", body);
    confirmed = { body, settings_id: j.settings_id };
    $("lab-rules-text").innerHTML = j.rules_text.map(x => `<li>${esc(x)}</li>`).join("");
    $("lab-settings-id").textContent = `Locked settings id ${j.settings_id} · ${j.market}${j.check_market ? " (also checked on " + j.check_market + ")" : ""} · ${body.days} days`;
    $("lab-confirm").hidden = false; $("lab-ok").checked = false; $("lab-run").disabled = true;
    $("lab-confirm").scrollIntoView({ block: "nearest", behavior: "smooth" });
  } catch (e) { showErr("lab-err", e.message); }
  finally { b.disabled = false; }
});
$("lab-ok").addEventListener("change", () => { $("lab-run").disabled = !$("lab-ok").checked || !confirmed; });
function busy(on, txt) {
  $("lab-busy").hidden = !on; if (txt) $("lab-busy-t").textContent = txt;
  if (on) { $("lab-empty").hidden = true; $("lab-out").innerHTML = ""; }
}
$("lab-run").addEventListener("click", async () => {
  if (!confirmed || !$("lab-ok").checked) return;
  const b = $("lab-run"); b.disabled = true;
  busy(true, "Loading candles and running your rules through the engine. A first run on a market can take a minute.");
  try {
    const body = Object.assign({}, confirmed.body, { confirmed: true, settings_id: confirmed.settings_id });
    if (editingId) body.strategy_id = editingId;
    const j = await api("POST", "/api/lab/build", body);
    lastBuild = { body: confirmed.body, out: j };
    renderBuild(j);
    $("lab-save").hidden = false; syncSave();
  } catch (e) { $("lab-empty").hidden = false; showErr("lab-err", e.message); }
  finally { busy(false); b.disabled = !$("lab-ok").checked; }
});
function signedIn() { return !!(window.CHRONOS_AUTH && window.CHRONOS_AUTH.user); }
function syncSave() {
  if ($("lab-save").hidden) return;
  $("lab-save-go").disabled = !signedIn();
  $("lab-save-go").textContent = editingId ? "Save changes to this strategy" : "Save rules";
  if (!signedIn()) $("lab-save-msg").innerHTML = `<a href="/signin?next=/lab">Sign in</a> to save rule sets to My strategies.`;
}
document.addEventListener("chronos:auth", () => { syncSave(); loadFromQuery(); });
$("lab-save-go").addEventListener("click", async () => {
  if (!lastBuild) return;
  const bd = lastBuild.body, name = $("lab-name").value.trim();
  if (!name) { $("lab-save-msg").textContent = "Give the strategy a name first."; return; }
  const body = { name, description: (lastBuild.out.rules_text || []).join(" ").slice(0, 1000), setup_type: "builder", rules: bd.rules,
    side: bd.side, markets: [lastBuild.out.market.market_id].concat(bd.check_market ? [bd.check_market] : []), tf: bd.tf, days: bd.days, rr: bd.rr,
    max_hold: bd.max_hold, slippage: bd.slippage, slippage_unit: "bps", check_market: bd.check_market || "" };
  $("lab-save-go").disabled = true;
  try {
    const j = editingId ? await api("PUT", `/api/library/strategies/${editingId}`, body) : await api("POST", "/api/library/strategies", body);
    editingId = j.strategy.id;
    $("lab-save-msg").innerHTML = `Saved as "${esc(j.strategy.name)}" in <a href="/?view=library">My strategies</a>. Runs from here are added to its history.`;
  } catch (e) { $("lab-save-msg").textContent = e.message; }
  finally { syncSave(); }
});
let queryDone = false;
async function loadFromQuery() {
  if (queryDone || !cat) return;
  const id = +new URLSearchParams(location.search).get("strategy");
  if (!id || !(window.CHRONOS_AUTH || {}).ready) return;
  queryDone = true;
  if (!signedIn()) { showErr("lab-err", "Sign in to open a saved strategy."); return; }
  try {
    const s = (await api("GET", `/api/library/strategies/${id}`)).strategy, sp = s.spec;
    if (sp.setup_type !== "builder") { showErr("lab-err", "That saved strategy was not made in the Strategy Builder. Open it from My strategies."); return; }
    editingId = s.id; $("lab-name").value = s.name;
    $("lab-market").value = (sp.markets[0] || "").split("|").pop().replace(/USDT$/, "");
    $("lab-check").value = sp.check_market ? sp.check_market.split("|").pop().replace(/USDT$/, "") : "";
    setSide(sp.side); $("lab-tf").value = sp.tf; $("lab-rr").value = sp.rr; $("lab-hold").value = sp.max_hold;
    $("lab-slip").value = sp.slippage; $("lab-days").value = sp.days; $("lab-days-v").textContent = sp.days;
    loadRules(sp.rules); drawGroups(); invalidate();
    $("lab-save").hidden = true;
    showErr("lab-err", ""); $("lab-then").insertAdjacentHTML("afterend", "");
    const note = document.createElement("p"); note.className = "help"; note.textContent = `Loaded "${s.name}" (settings id ${sp.settings_id}). Check the rules and confirm to run it; the result is saved to its history.`;
    $("lab-describe").before(note);
  } catch (e) { showErr("lab-err", e.message); }
}

// ---------------------------------------------------------------- result rendering
function card(k, v, d, c) { return `<div class="card kpi"><div class="k">${k}</div><div class="v ${c || ""}">${v}</div>${d ? `<div class="d">${d}</div>` : ""}</div>`; }
function provBlock(p, costs) {
  return `<div class="provenance"><b>Data:</b> ${esc(p.text || "")}<br>
    Window tested: ${day(p.from_ms)} to ${day(p.to_ms)} (${p.days} days, ${p.bars.toLocaleString("en-US")} ${esc(p.interval)} candles loaded incl. warm-up).
    Data fingerprint <code>${esc(p.fingerprint)}</code>.${costs ? `<br>Costs: commission ${costs.fees.commission_pct_per_fill}% per fill, swap ${costs.fees.swap_pct_per_day}% per day, slippage ${esc(costs.slippage)}. ${esc(costs.tie_rule || "")}. ${esc(costs.lookahead_rule || "")}.` : ""}</div>`;
}
function spark(eq) {
  if (!eq || eq.length < 2) return "";
  const ys = eq.map(p => p[1]), lo = Math.min(0, ...ys), hi = Math.max(0, ...ys), W = 600, H = 120;
  const x = i => (i / (eq.length - 1)) * W, y = v => H - ((v - lo) / ((hi - lo) || 1)) * H;
  return `<svg class="lab-spark" viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" role="img" aria-label="Equity curve in R after costs">
    <line x1="0" x2="${W}" y1="${y(0)}" y2="${y(0)}" class="z"/><polyline points="${eq.map((p, i) => x(i).toFixed(1) + "," + y(p[1]).toFixed(1)).join(" ")}"/></svg>`;
}
function lpTable(lp) {
  const E = lp.earlier, L = lp.later;
  const row = (k, f) => `<tr><td>${k}</td><td class="r">${f(E)}</td><td class="r">${f(L)}</td></tr>`;
  return `<div class="tbl-wrap"><table><thead><tr><th>Metric</th><th class="r">Earlier ${Math.round(lp.split * 100)}%<br><span class="muted">${day(lp.from_ms)} to ${day(lp.split_ms)}</span></th>
    <th class="r">Later ${100 - Math.round(lp.split * 100)}% (not used to pick settings)<br><span class="muted">${day(lp.split_ms)} to ${day(lp.to_ms)}</span></th></tr></thead><tbody>
    ${row("Closed trades", b => b.trades)}${row("Win rate", b => pct(b.win_rate))}
    ${row("Expectancy", b => `<span class="${cls(b.expectancy_r)}">${sR(b.expectancy_r)}</span>`)}
    ${row("Profit factor", b => b.profit_factor_infinite ? "no losses" : num(b.profit_factor))}
    ${row("Max drawdown", b => num(b.max_drawdown_r) + "R")}${row("t-stat", b => num(b.t_stat))}</tbody></table></div>`;
}
function renderBuild(j) {
  const r = j.result, e = j.edge || {}, lp = j.later_period, o = j.other_market;
  const warn = lp.status === "disagrees" ? "warn" : "muted";
  const lr = j.library_run;
  $("lab-out").innerHTML = `
  <div class="panel">
    <div class="panel-h">Strategy Builder result <span class="muted">${esc(j.market.market_id)} · ${esc(j.settings.tf)} · ${esc(j.settings.side)} · settings id ${esc(j.settings_id)}</span></div>
    <p class="verdict"><span class="edge-band band-${esc(e.band || "none")}">Edge Score ${e.score != null ? e.score : "-"}/100 ${esc(e.label || "")}</span> ${esc(r.verdict)}</p>
    ${e.capped ? `<p class="muted small">Score capped because ${esc(e.caps.map(c => c.reason).join("; "))}.</p>` : ""}
    <div class="kpis lab-kpis">
      ${card("Closed trades", r.closed, `${r.setups} signals found; one trade open at a time`)}
      ${card("Win rate", pct(r.win_rate), `${r.wins} wins, ${r.losses} losses`)}
      ${card("Expectancy", sR(r.expectancy_r), "per trade after costs", cls(r.expectancy_r))}
      ${card("Profit factor", pf(r), "after costs")}
      ${card("Net R", sR(r.total_r).replace(/R$/, "") + "R", `costs ${num(r.costs_r)}R`, cls(r.total_r))}
      ${card("Max drawdown", num(r.max_drawdown_r) + "R", "closed trades, in order")}
      ${card("t-statistic", num(r.t_stat), "distance of the average from zero")}
      ${card("Avg time in trade", num(r.avg_hours, 1) + "h", "")}
    </div>
    ${spark(r.equity)}
    ${lr ? `<p class="help">${lr.saved ? `Saved to the strategy's history as run #${lr.id}.` : esc(lr.error || "")}${lr.settings_tested > 1 ? ` This strategy has now been tested with ${lr.settings_tested} different settings. The more versions you try, the more likely the best one is luck.` : ""}</p>` : ""}
  </div>
  <div class="panel">
    <div class="panel-h">Curve-fit guard <span class="muted">locked settings, later period</span></div>
    <p class="${warn === "warn" ? "warn" : "verdict"}">${esc(lp.text)}</p>
    ${lpTable(lp)}
    <p class="help">${esc(lp.rule)}</p>
    ${o ? (o.error ? `<p class="warn">Second market ${esc(o.market)} could not be tested: ${esc(o.error)}</p>` : `
      <h3 class="lab-h3">Same locked settings on ${esc(o.market)}</h3>
      <div class="tbl-wrap"><table><thead><tr><th>Market</th><th class="r">Trades</th><th class="r">Win rate</th><th class="r">Expectancy</th><th class="r">Profit factor</th><th class="r">Max DD</th><th class="r">Edge Score</th><th>Later period</th></tr></thead><tbody>
      <tr><td>${esc(j.market.market_id)}</td><td class="r">${r.closed}</td><td class="r">${pct(r.win_rate)}</td><td class="r ${cls(r.expectancy_r)}">${sR(r.expectancy_r)}</td><td class="r">${pf(r)}</td><td class="r">${num(r.max_drawdown_r)}R</td><td class="r">${e.score}</td><td>${esc(lp.status.replace("_", " "))}</td></tr>
      <tr><td>${esc(o.market)}</td><td class="r">${o.closed}</td><td class="r">${pct(o.win_rate)}</td><td class="r ${cls(o.expectancy_r)}">${sR(o.expectancy_r)}</td><td class="r">${pf(o)}</td><td class="r">${num(o.max_drawdown_r)}R</td><td class="r">${o.edge_score}</td><td>${esc(o.later_period.status.replace("_", " "))}</td></tr>
      </tbody></table></div><p class="help">${esc(o.provenance.text || "")}</p>`) : ""}
    <ul class="lab-notes">${j.notes.map(n => `<li>${esc(n)}</li>`).join("")}</ul>
  </div>
  <div class="panel">
    <div class="panel-h">Rules tested <span class="muted">exactly as confirmed</span></div>
    <ol class="lab-rules">${j.rules_text.map(x => `<li>${esc(x)}</li>`).join("")}</ol>
    ${j.conditions && j.conditions.headline ? `<p class="help"><b>Market conditions:</b> ${esc(j.conditions.headline)}</p>` : ""}
    ${(j.data_quality && j.data_quality.messages || []).map(m => `<p class="warn">${esc(m)}</p>`).join("")}
    ${provBlock(j.provenance, j.costs)}
    <p class="muted small">Engine ${esc(j.engine_version || "")}, generated ${esc(j.generated)} (UTC). ${esc(e.disclaimer || "")}</p>
  </div>`;
  $("lab-out").scrollIntoView({ block: "start", behavior: "smooth" });
}

// ---------------------------------------------------------------- Edge Discovery
function combos(k) { return k < 2 ? 0 : k + k * (k - 1) / 2 + (k >= 3 ? 1 : 0); }
function drawDisc() {
  $("lab-disc-list").innerHTML = cat.groups.map(g => `<div class="lab-disc-g"><b>${esc(g.group)}</b>${g.items.map(i => `
    <label class="chk"><input type="checkbox" data-d="${i.id}" ${discPick.has(i.id) ? "checked" : ""}><span class="box" aria-hidden="true"></span>
    <span>${esc(i.label)} <span class="lab-kind k-${i.kind}">${i.kind === "event" ? "Event" : "State"}</span><span class="muted">${esc(ruleText(i.id, {}))}</span></span></label>`).join("")}</div>`).join("");
  syncDisc();
}
function syncDisc() {
  const k = discPick.size, d = cat.discovery;
  const ok = k >= d.min && k <= d.max;
  $("lab-disc-run").disabled = !ok;
  $("lab-disc-count").textContent = ok ? `${k} conditions: ${combos(k)} combinations (each alone, every pair${k >= 3 ? ", and all " + k + " together" : ""}). Cap: ${d.max} conditions, ${d.max_combinations} combinations.`
    : `Pick ${d.min} to ${d.max} conditions (${k} picked). The cap keeps a run usable on the free server.`;
}
$("lab-disc-list").addEventListener("change", e => {
  const id = e.target.dataset.d; if (!id) return;
  if (e.target.checked) { if (discPick.size >= cat.discovery.max) { e.target.checked = false; showErr("lab-disc-err", `Up to ${cat.discovery.max} conditions at once.`); return; } discPick.add(id); }
  else discPick.delete(id);
  showErr("lab-disc-err", ""); syncDisc();
});
$("lab-disc-run").addEventListener("click", async () => {
  showErr("lab-disc-err", "");
  const b = $("lab-disc-run"); b.disabled = true;
  busy(true, `Running ${combos(discPick.size)} combinations on the same candles. This can take a minute or two.`);
  try {
    const j = await api("POST", "/api/lab/discover", Object.assign(common(), { conditions: [...discPick].map(id => ({ id, params: {} })), stop: stop() }));
    renderDisc(j);
  } catch (e) { $("lab-empty").hidden = false; showErr("lab-disc-err", e.message); }
  finally { busy(false); syncDisc(); }
});
function flag(r) {
  const f = [];
  if (r.error) return `<span class="lab-flag bad">${esc(r.error)}</span>`;
  if (r.sample === "too_few") f.push(`<span class="lab-flag bad">too few trades</span>`);
  else if (r.sample === "small") f.push(`<span class="lab-flag">small sample</span>`);
  if (r.later_status === "disagrees") f.push(`<span class="lab-flag bad">later period disagrees</span>`);
  if (r.later_status === "too_few") f.push(`<span class="lab-flag">later period too small</span>`);
  if (r.clears_bar) f.push(`<span class="lab-flag good">clears the multiple-testing bar</span>`);
  return f.join(" ");
}
function renderDisc(j) {
  const rows = j.rows;
  $("lab-out").innerHTML = `
  <div class="panel">
    <div class="panel-h">Edge Discovery <span class="muted">${esc(j.market.market_id)} · ${esc(j.settings.tf)} · ${esc(j.settings.side)} · ${j.combinations_tried} combinations tried</span></div>
    <p class="verdict">${esc(j.lead)}</p>
    ${j.same_candles ? "" : `<p class="warn">Not every row used identical candles. Treat the comparison with care.</p>`}
    <div class="tbl-wrap lab-disc-tbl"><table><thead><tr><th>Combination (AND)</th><th class="r">Trades</th><th class="r">Win rate</th><th class="r">Expectancy</th><th class="r">Profit factor</th><th class="r">Max DD</th><th class="r">t</th><th class="r">Edge Score</th><th class="r">Later period</th><th>Flags</th></tr></thead><tbody>
    ${rows.map(r => r.error ? `<tr><td>${esc(r.name)}</td><td colspan="9">${flag(r)}</td></tr>` : `<tr class="${r.sample === "too_few" ? "lab-dim" : ""}"><td>${esc(r.name)}</td><td class="r">${r.closed}</td><td class="r">${pct(r.win_rate)}</td>
      <td class="r ${cls(r.expectancy_r)}">${sR(r.expectancy_r)}</td><td class="r">${pf(r)}</td><td class="r">${num(r.max_drawdown_r)}R</td><td class="r">${num(r.t_stat)}</td>
      <td class="r">${r.edge_score}</td><td class="r"><span class="${cls(r.later_expectancy_r)}">${sR(r.later_expectancy_r)}</span> <span class="muted">(${r.later_trades})</span></td><td>${flag(r)}</td></tr>`).join("")}
    </tbody></table></div>
    <ul class="lab-notes">${j.summary.map(x => `<li>${esc(x)}</li>`).join("")}</ul>
  </div>
  <div class="panel">
    <div class="panel-h">How this was tested</div>
    <ul class="lab-notes">${j.method.map(x => `<li>${esc(x)}</li>`).join("")}</ul>
    <ol class="lab-rules">${j.conditions_text.map(x => `<li>${esc(x)}</li>`).join("")}</ol>
    <p class="help">${esc(j.stop_text)} One take-profit at ${j.settings.rr}R. Later period = the last third of the window by signal time; settings are the catalogue defaults and were not tuned.</p>
    ${provBlock(j.provenance, j.costs)}
    <p class="muted small">Engine ${esc(j.engine_version || "")}, generated ${esc(j.generated)} (UTC). Past results only; not a prediction or financial advice.</p>
  </div>`;
  $("lab-out").scrollIntoView({ block: "start", behavior: "smooth" });
}

// ---------------------------------------------------------------- tabs and shared inputs
function setTab(t) {
  tab = t;
  $("lab-tabs").querySelectorAll("button[data-tab]").forEach(b => { const on = b.dataset.tab === t; b.classList.toggle("on", on); b.setAttribute("aria-selected", String(on)); });
  $("lab-build").hidden = t !== "build"; $("lab-disc").hidden = t !== "disc";
}
$("lab-tabs").addEventListener("click", e => { const b = e.target.closest("button[data-tab]"); if (b) setTab(b.dataset.tab); });
function setSide(s) {
  side = s;
  $("lab-side").querySelectorAll("button").forEach(b => { const on = b.dataset.s === s; b.classList.toggle("on", on); b.classList.toggle("long", on && s === "long"); b.classList.toggle("short", on && s === "short"); b.setAttribute("aria-pressed", String(on)); });
  if (cat) { drawGroups(); drawDisc(); }
  invalidate();
}
$("lab-side").addEventListener("click", e => { const b = e.target.closest("button[data-s]"); if (b) setSide(b.dataset.s); });
$("lab-days").addEventListener("input", () => { $("lab-days-v").textContent = $("lab-days").value; invalidate(); });
["lab-market", "lab-tf", "lab-rr", "lab-stop-m", "lab-hold", "lab-slip", "lab-check"].forEach(id => $(id).addEventListener("input", invalidate));
$("lab-stop").addEventListener("change", () => { const s = cat.stops[$("lab-stop").value]; $("lab-stop-m").value = s.mult.default; invalidate(); });

(async () => {
  try {
    cat = await api("GET", "/api/lab/catalogue");
    cat.groups.forEach(g => g.items.forEach(i => { byId[i.id] = i; }));
    $("lab-unavail").textContent = cat.unavailable.map(u => `${u.label} is not offered: ${u.reason}`).join(" ");
    $("lab-disc-range").textContent = `${cat.discovery.min} to ${cat.discovery.max}`;
    const d = cat.days; $("lab-days").min = d.min; $("lab-days").max = d.max;
    drawGroups(); drawDisc(); syncStop();
    if (new URLSearchParams(location.search).get("tab") === "discover") setTab("disc");
    loadFromQuery();
  } catch (e) { showErr("lab-err", "Could not load the condition catalogue: " + e.message); }
  try {
    const j = await (await fetch("/api/markets")).json();
    const seen = new Set();
    $("lab-markets").innerHTML = (j.markets || []).filter(m => m.default_venue !== false && !seen.has(m.symbol) && seen.add(m.symbol))
      .map(m => `<option value="${esc(m.symbol)}">${esc(m.family_label || "")}</option>`).join("");
  } catch (_) {}
})();
})();
