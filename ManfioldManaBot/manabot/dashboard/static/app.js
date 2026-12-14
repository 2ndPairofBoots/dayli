/* ManaBot dashboard. No framework, no build step.
 *
 * Everything that came from outside (market questions, news titles, model output) is
 * inserted with textContent only. Nothing here assigns to innerHTML, and links are
 * only created for http(s) URLs.
 */
"use strict";

const TOKEN_KEY = "manabot.token";
const state = { tab: "overview", market: null, status: null, timer: null, oppStatus: "" };

// ---------------------------------------------------------------- DOM helpers
function h(tag, attrs, ...children) {
  const el = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (value === null || value === undefined || value === false) continue;
    if (key === "class") el.className = value;
    else if (key === "text") el.textContent = value;
    else if (key === "onclick") el.addEventListener("click", value);
    else if (key === "onchange") el.addEventListener("change", value);
    else if (key === "oninput") el.addEventListener("input", value);
    else if (key === "href") { if (/^https?:\/\//i.test(String(value))) { el.setAttribute("href", value); el.setAttribute("target", "_blank"); el.setAttribute("rel", "noopener noreferrer"); } }
    else el.setAttribute(key, value === true ? "" : String(value));
  }
  append(el, children);
  return el;
}
function append(el, children) {
  for (const child of children.flat(Infinity)) {
    if (child === null || child === undefined || child === false) continue;
    el.appendChild(child instanceof Node ? child : document.createTextNode(String(child)));
  }
}
function svg(tag, attrs, ...children) {
  const el = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (key === "text") el.textContent = value; else el.setAttribute(key, String(value));
  }
  for (const child of children.flat()) if (child) el.appendChild(child);
  return el;
}
const $ = (id) => document.getElementById(id);

// ---------------------------------------------------------------- formatting
const isNum = (x) => typeof x === "number" && Number.isFinite(x);
// Values that round to zero print as "0", never "-0".
const zeroed = (x, d) => (Math.abs(x) < 0.5 / 10 ** d ? 0 : x);
const mana = (x, d = 0) => (isNum(x) ? zeroed(x, d).toLocaleString("en-US", { minimumFractionDigits: d, maximumFractionDigits: d }) : "-");
const signed = (x, d = 0) => (isNum(x) ? (zeroed(x, d) > 0 ? "+" : "") + mana(x, d) : "-");
const pct = (x, d = 1) => (isNum(x) ? (x * 100).toFixed(d) + "%" : "-");
const spct = (x, d = 1) => (isNum(x) ? (x > 0 ? "+" : "") + (x * 100).toFixed(d) + "%" : "-");
const num = (x, d = 3) => (isNum(x) ? x.toFixed(d) : "-");
const tone = (x) => (!isNum(x) || x === 0 ? "" : x > 0 ? "good" : "bad");
function ago(ts) {
  if (!isNum(ts)) return "-";
  const s = Date.now() / 1000 - ts;
  if (s < 0) return "in " + until(ts);
  if (s < 90) return Math.round(s) + "s ago";
  if (s < 5400) return Math.round(s / 60) + "m ago";
  if (s < 129600) return Math.round(s / 3600) + "h ago";
  return Math.round(s / 86400) + "d ago";
}
function until(ts) {
  if (!isNum(ts)) return "-";
  const s = ts - Date.now() / 1000;
  if (s <= 0) return "closed";
  if (s < 5400) return Math.round(s / 60) + "m";
  if (s < 129600) return Math.round(s / 3600) + "h";
  return Math.round(s / 86400) + "d";
}
const day = (ts) => (isNum(ts) ? new Date(ts * 1000).toISOString().slice(0, 10) : "-");
const stamp = (ts) => (isNum(ts) ? new Date(ts * 1000).toLocaleString() : "-");
const words = (s) => String(s || "").replace(/_/g, " ");

// ---------------------------------------------------------------- API
async function api(path, options = {}) {
  const headers = { Accept: "application/json" };
  const token = sessionStorage.getItem(TOKEN_KEY);
  if (token) headers["X-Manabot-Token"] = token;
  if (options.body !== undefined) headers["Content-Type"] = "application/json";
  const response = await fetch(path, { method: options.method || "GET", headers, body: options.body !== undefined ? JSON.stringify(options.body) : undefined, cache: "no-store" });
  let data = null;
  try { data = await response.json(); } catch (_) { /* empty body */ }
  if (!response.ok) {
    const detail = data && data.detail ? (typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail)) : response.statusText;
    const error = new Error(detail || "Request failed");
    error.status = response.status;
    throw error;
  }
  return data;
}

/** Run an action that needs the token. Asks for the token once if it is missing or wrong. */
async function act(path, options = {}, okMessage = "Done") {
  for (let attempt = 0; attempt < 2; attempt++) {
    try {
      const result = await api(path, { method: "POST", ...options });
      if (okMessage) toast(okMessage, "ok");
      return result;
    } catch (error) {
      if (error.status === 401 && attempt === 0) {
        sessionStorage.removeItem(TOKEN_KEY);
        if (!(await askToken())) return null;
        continue;
      }
      toast(error.message, "error");
      return null;
    }
  }
  return null;
}

// ---------------------------------------------------------------- dialogs
function ask({ title, text, input = false, placeholder = "", okLabel = "OK", danger = false }) {
  return new Promise((resolve) => {
    const dialog = $("dialog");
    $("dialog-title").textContent = title;
    $("dialog-text").textContent = text || "";
    const field = $("dialog-input");
    field.classList.toggle("hidden", !input);
    field.value = "";
    field.placeholder = placeholder;
    const ok = $("dialog-ok");
    ok.textContent = okLabel;
    ok.className = "btn " + (danger ? "danger" : "primary");
    const finish = (value) => { dialog.close(); cleanup(); resolve(value); };
    const onSubmit = (event) => { event.preventDefault(); finish(input ? field.value : true); };
    const onCancel = () => finish(null);
    const cleanup = () => { $("dialog-form").removeEventListener("submit", onSubmit); $("dialog-cancel").removeEventListener("click", onCancel); dialog.removeEventListener("cancel", onCancel); };
    $("dialog-form").addEventListener("submit", onSubmit);
    $("dialog-cancel").addEventListener("click", onCancel);
    dialog.addEventListener("cancel", onCancel);
    dialog.showModal();
    if (input) field.focus();
  });
}
async function askToken() {
  const value = await ask({
    title: "Dashboard token",
    text: "Actions need the dashboard token. It is the MANABOT_DASHBOARD_TOKEN value from your environment, or the contents of data/dashboard_token.txt. It is kept for this browser tab only.",
    input: true, placeholder: "token", okLabel: "Unlock",
  });
  if (!value || !value.trim()) return false;
  sessionStorage.setItem(TOKEN_KEY, value.trim());
  updateUnlock();
  return true;
}
function updateUnlock() {
  $("unlock-btn").textContent = sessionStorage.getItem(TOKEN_KEY) ? "Lock actions" : "Unlock actions";
}
let toastTimer = null;
function toast(message, kind = "") {
  const el = $("toast");
  el.textContent = message;
  el.className = "toast " + kind;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.add("hidden"), kind === "error" ? 9000 : 4000);
}

// ---------------------------------------------------------------- small components
const panel = (title, ...children) => h("section", { class: "panel" }, title ? h("h2", { text: title }) : null, children);
const card = (label, value, sub, cls) => h("div", { class: "card" }, h("div", { class: "label", text: label }), h("div", { class: "value " + (cls || ""), text: value }), sub ? h("div", { class: "sub", text: sub }) : null);
const tag = (text, cls) => h("span", { class: "tag " + (cls || String(text)), text: words(text) });
const note = (text, strong) => h("div", { class: "note" + (strong ? " strong" : ""), text });
const empty = (text) => h("div", { class: "empty", text });
const kv = (pairs) => h("dl", { class: "kv" }, pairs.filter(Boolean).map(([k, v]) => [h("dt", { text: k }), h("dd", {}, v)]));
const list = (items) => (items && items.length ? h("ul", { class: "plain" }, items.map((item) => h("li", { text: item }))) : h("p", { class: "muted", text: "None." }));
const marketLink = (row, id) => h("span", {}, h("a", { href: row.url || "", text: row.question || id || row.market_id }), row.url ? null : null);

function table(columns, rows, { onRow, emptyText = "Nothing to show." } = {}) {
  if (!rows || !rows.length) return empty(emptyText);
  const head = h("tr", {}, columns.map((c) => h("th", { class: c.num ? "num" : "", text: c.label, title: c.title || null })));
  const body = rows.map((row) => {
    const tr = h("tr", { class: onRow ? "clickable" : "" }, columns.map((c) => {
      const value = c.render(row);
      return h("td", { class: (c.num ? "num " : "") + (c.cls ? (typeof c.cls === "function" ? c.cls(row) : c.cls) : "") }, value);
    }));
    if (onRow) tr.addEventListener("click", (event) => { if (!event.target.closest("a, button")) onRow(row); });
    return tr;
  });
  return h("div", { class: "table-wrap" }, h("table", {}, h("thead", {}, head), h("tbody", {}, body)));
}

function meter(label, used, text) {
  const fill = h("div", { class: "fill" + (used >= 1 ? " over" : used >= 0.8 ? " high" : "") });
  fill.style.width = Math.max(0, Math.min(1, isNum(used) ? used : 0)) * 100 + "%";
  return h("div", { class: "meter" }, h("div", { class: "head" }, h("span", { text: label }), h("span", { class: "muted", text })), h("div", { class: "track" }, fill));
}

function lineChart(series, { format = (v) => mana(v), reference = null, min = null, max = null } = {}) {
  // series: [{points: [[x, y], ...], cls}]
  const all = series.flatMap((s) => s.points);
  if (all.length < 2) return empty("Not enough history for a chart yet.");
  const W = 800, H = 220, L = 56, R = 10, T = 10, B = 22;
  const xs = all.map((p) => p[0]), ys = all.map((p) => p[1]).concat(reference !== null ? [reference] : []);
  const x0 = Math.min(...xs), x1 = Math.max(...xs);
  let y0 = Math.min(...ys), y1 = Math.max(...ys);
  if (y0 === y1) { const half = Math.abs(y0) * 0.05 || 1; y0 -= half; y1 += half; }  // a flat series still gets a sensible scale
  const pad = (y1 - y0) * 0.08; y0 -= pad; y1 += pad;
  if (min !== null) y0 = Math.max(y0, min);
  if (max !== null) y1 = Math.min(y1, max);
  const X = (x) => L + ((x - x0) / (x1 - x0 || 1)) * (W - L - R);
  const Y = (y) => T + (1 - (y - y0) / (y1 - y0)) * (H - T - B);
  const root = svg("svg", { class: "chart", viewBox: `0 0 ${W} ${H}`, preserveAspectRatio: "none", role: "img" });
  for (let i = 0; i <= 4; i++) {
    const y = y0 + ((y1 - y0) * i) / 4;
    root.appendChild(svg("line", { class: "axis", x1: L, x2: W - R, y1: Y(y), y2: Y(y) }));
    root.appendChild(svg("text", { x: L - 6, y: Y(y) + 3, "text-anchor": "end", text: format(y) }));
  }
  root.appendChild(svg("text", { x: L, y: H - 6, text: day(x0) }));
  root.appendChild(svg("text", { x: W - R, y: H - 6, "text-anchor": "end", text: day(x1) }));
  if (reference !== null) root.appendChild(svg("line", { class: "line2", x1: L, x2: W - R, y1: Y(reference), y2: Y(reference) }));
  for (const s of series) {
    root.appendChild(svg("polyline", { class: s.cls || "line", points: s.points.map((p) => `${X(p[0]).toFixed(1)},${Y(p[1]).toFixed(1)}`).join(" ") }));
  }
  return root;
}

function calibrationChart(bins) {
  if (!bins || !bins.length) return empty("No resolved forecasts yet.");
  const W = 360, H = 260, L = 34, R = 10, T = 10, B = 26;
  const X = (v) => L + v * (W - L - R), Y = (v) => T + (1 - v) * (H - T - B);
  const root = svg("svg", { class: "chart", viewBox: `0 0 ${W} ${H}`, role: "img" });
  for (const v of [0, 0.25, 0.5, 0.75, 1]) {
    root.appendChild(svg("line", { class: "axis", x1: L, x2: W - R, y1: Y(v), y2: Y(v) }));
    root.appendChild(svg("text", { x: L - 5, y: Y(v) + 3, "text-anchor": "end", text: (v * 100).toFixed(0) + "%" }));
    root.appendChild(svg("text", { x: X(v), y: H - 8, "text-anchor": "middle", text: (v * 100).toFixed(0) + "%" }));
  }
  root.appendChild(svg("line", { class: "line2", x1: X(0), y1: Y(0), x2: X(1), y2: Y(1) }));
  const most = Math.max(...bins.map((b) => b.n));
  for (const b of bins) root.appendChild(svg("circle", { class: "dot", cx: X(b.mean_pred), cy: Y(b.observed), r: 3 + 6 * Math.sqrt(b.n / most) }));
  return root;
}

// ---------------------------------------------------------------- header
async function refreshHeader() {
  let status;
  try { status = await api("/api/status"); } catch (error) { showBanner("Cannot reach the bot: " + error.message); return; }
  state.status = status;
  const badge = $("mode-badge");
  badge.textContent = status.mode === "live" ? "Live trading" : "Paper trading";
  badge.className = "badge " + status.mode;
  const flag = $("state-badge");
  const killed = status.kill_switch && status.kill_switch.active, paused = status.pause && status.pause.active;
  flag.classList.toggle("hidden", !killed && !paused);
  flag.textContent = killed ? "Stopped" : "Paused";
  flag.className = "badge " + (killed ? "stopped" : paused ? "paused" : "hidden");
  $("stop-btn").textContent = killed ? "Release stop" : "Emergency stop";
  $("stop-btn").className = "btn " + (killed ? "ghost" : "danger");
  const cycle = status.last_cycle;
  $("cycle-info").textContent = status.cycle_running ? "cycle running..." : cycle ? "last cycle " + ago(cycle.started_ts) + (cycle.error ? " (error)" : "") : "no cycle yet";
  const pending = $("pending-count");
  pending.classList.toggle("hidden", !status.pending_approvals);
  pending.textContent = status.pending_approvals || "";
  const problems = [];
  if (killed) problems.push("Emergency stop is engaged: " + (status.kill_switch.reason || "no reason given") + ". No orders will be placed until it is released.");
  if (paused) problems.push("New entries are paused: " + (status.pause.reason || ""));
  if (cycle && cycle.error) problems.push("Last cycle failed: " + cycle.error);
  if (status.unresolved_orders) problems.push(status.unresolved_orders + " order(s) have an unconfirmed outcome and are being reconciled against Manifold.");
  if (status.data && status.data.enabled === false && status.strategy_requires_data) {
    problems.push("Data signals are disabled, so no new positions will be opened.");
  } else if (status.data && status.data.enabled && !status.data.sportsbook && status.data.use_sportsbook !== false) {
    /* sportsbook is optional; do not warn as a blocker */
  }
  if (!status.research.available && status.strategy_requires_research) {
    problems.push("LLM research is required by the current settings but no LLM is configured.");
  }
  showBanner(problems.join(" "), !killed && !paused && !(cycle && cycle.error) && !status.unresolved_orders);
}
function showBanner(text, info = false) {
  const el = $("banner");
  el.textContent = text;
  el.className = "banner" + (info ? " info" : "") + (text ? "" : " hidden");
}

// ---------------------------------------------------------------- views
async function viewOverview() {
  const o = await api("/api/overview");
  const paper = o.mode === "paper";
  const root = h("div", {});
  if (paper) root.appendChild(note("Paper trading: fills are simulated against the real pools at the time of each decision. No mana is at stake and nothing here is evidence of live performance."));
  if (o.halts && o.halts.length) root.appendChild(note("New entries are blocked: " + o.halts.join("; "), true));
  if (o.notes && o.notes.length) root.appendChild(note(o.notes.join(" "), true));
  root.appendChild(h("div", { class: "grid cards" },
    card("Net worth", mana(o.net_worth), o.total_return !== null ? spct(o.total_return) + " since start" : (o.mode === "live" ? "Manifold balance + investment" : null), tone(o.total_return)),
    card("Cash", mana(o.balance), "reserve " + mana(o.limits.cash_reserve.limit)),
    card("At risk", mana(o.at_risk), (o.mode === "live" ? "Manifold investment value · " : "") + pct(o.utilization) + " of net worth"),
    card("Unrealised P&L", signed(o.unrealized_pnl), "open positions, marked to market", tone(o.unrealized_pnl)),
    card("Realised P&L", signed(o.realized_pnl), "closed and resolved", tone(o.realized_pnl)),
    card("Drawdown", pct(o.drawdown), "from peak " + mana(o.peak_net_worth), o.drawdown > 0.05 ? "bad" : ""),
    card("Today", spct(-o.daily_loss, 2), "change since the day began", tone(-o.daily_loss)),
    card("Positions", String(o.positions.total), o.positions.bot + " bot, " + o.positions.external + " external"),
  ));
  const curve = (o.equity_curve || []).map((p) => [p.ts, p.net_worth]);
  const limits = o.limits;
  const m = (label, l, fmt) => meter(label, l.used, fmt(l.value) + " of " + fmt(l.limit));
  root.appendChild(h("div", { class: "grid two" },
    panel("Net worth over time", lineChart([{ points: curve }], { reference: isNum(o.initial_net_worth) ? o.initial_net_worth : null })),
    panel("Risk limits in use",
      m("Capital at risk", limits.utilization, pct), m("Largest single market", limits.largest_market, pct), m("Largest event cluster", limits.largest_event, pct),
      m("Largest category", limits.largest_category, pct), m("Daily loss", limits.daily_loss, pct), m("Drawdown", limits.drawdown, pct),
      m("Bot positions", limits.open_positions, (v) => mana(v)),
      h("div", { class: limits.cash_reserve.ok ? "muted small" : "bad small", text: "Cash reserve: " + mana(limits.cash_reserve.value) + " available, " + mana(limits.cash_reserve.limit) + " must stay uninvested." })),
  ));
  root.appendChild(panel("Exposure by category", table([
    { label: "Category", render: (r) => r.name },
    { label: "Exposure", num: true, render: (r) => mana(r.exposure) },
    { label: "Share of net worth", num: true, render: (r) => pct(r.frac) },
  ], o.exposure_by_category, { emptyText: "No open positions." })));
  return root;
}

async function viewPositions() {
  const [open, closed] = await Promise.all([api("/api/positions"), api("/api/positions/closed")]);
  const root = h("div", {});
  root.appendChild(panel("Open positions", table([
    { label: "Market", cls: "q", render: (r) => marketLink(r) },
    { label: "Side", render: (r) => r.side },
    { label: "Shares", num: true, render: (r) => mana(r.shares) },
    { label: "Cost", num: true, render: (r) => mana(r.cost_basis) },
    { label: "Value", num: true, render: (r) => mana(r.value) },
    { label: "Net P&L", num: true, cls: (r) => tone(r.unrealized_pnl), render: (r) => signed(r.unrealized_pnl) },
    { label: "Price", num: true, title: "Current price of the held side", render: (r) => pct(r.price, 0) },
    { label: "Estimate", num: true, title: "Our probability that the held side wins", render: (r) => (r.estimate ? pct(r.estimate.p_side, 0) + " \u00b1" + (r.estimate.sigma * 100).toFixed(0) : "-") },
    { label: "Edge left", num: true, cls: (r) => (r.estimate ? tone(r.estimate.edge_remaining) : ""), render: (r) => (r.estimate ? spct(r.estimate.edge_remaining, 0) : "-") },
    { label: "Closes", num: true, render: (r) => until(r.close_time) },
    { label: "Category", render: (r) => r.category },
    { label: "Source", title: "bot = opened by this system; external = opened by you or another tool, never sold by the bot", render: (r) => tag(r.source, r.source === "bot" ? "info" : "") },
  ], open.positions, { onRow: (r) => openMarket(r.market_id), emptyText: "No open positions in " + open.mode + " mode." })));
  root.appendChild(panel("Closed and resolved", table([
    { label: "Market", cls: "q", render: (r) => marketLink(r) },
    { label: "Side", render: (r) => r.side },
    { label: "Outcome", render: (r) => (r.status === "resolved" ? "resolved " + (r.resolution || "") : "sold") },
    { label: "Entry price", num: true, render: (r) => (isNum(r.entry_prob) ? pct(r.side === "YES" ? r.entry_prob : 1 - r.entry_prob, 0) : "-") },
    { label: "Our estimate at entry", num: true, render: (r) => (isNum(r.entry_est_prob) ? pct(r.side === "YES" ? r.entry_est_prob : 1 - r.entry_est_prob, 0) : "-") },
    { label: "Net profit", num: true, cls: (r) => tone(r.realized_pnl), render: (r) => signed(r.realized_pnl, 1) },
    { label: "Closed", num: true, render: (r) => ago(r.closed_ts) },
  ], closed.positions, { onRow: (r) => openMarket(r.market_id), emptyText: "Nothing has closed yet." })));
  return root;
}

async function viewTransactions() {
  const data = await api("/api/transactions");
  const t = data.totals || {};
  const root = h("div", {});
  root.appendChild(h("div", { class: "grid cards" },
    card("Fills", String(t.n_fills || 0), "every buy/sell that executed"),
    card("Open holds", String(t.n_open || 0), "marked to market"),
    card("Fully closed", String(t.n_closed || 0), "sold off or resolved"),
    card("Open net P&L", signed(t.unrealized_pnl), "all current holds", tone(t.unrealized_pnl)),
    card("Closed net profit", signed(t.realized_pnl, 1), "fully exited trades", tone(t.realized_pnl)),
    card("Combined net", signed(t.net_pnl, 1), "open + closed", tone(t.net_pnl)),
  ));
  root.appendChild(panel("Every transaction", table([
    { label: "When", render: (r) => ago(r.created_ts) },
    { label: "Action", render: (r) => r.action || ((r.kind === "sell" ? "Sell " : "Buy ") + (r.side || "")) },
    { label: "Market", cls: "q", render: (r) => marketLink(r) },
    { label: "Status", render: (r) => tag(r.status) },
    { label: "Mana", num: true, render: (r) => mana(r.filled_amount, 1) },
    { label: "Shares", num: true, render: (r) => mana(r.filled_shares, 2) },
    { label: "Avg price", num: true, render: (r) => pct(r.avg_price, 1) },
    { label: "Cash", num: true, cls: (r) => tone(r.cash_delta), title: "Buys spend mana (−); sells return mana (+)", render: (r) => signed(r.cash_delta, 1) },
    { label: "Strategy", render: (r) => r.strategy || "-" },
  ], data.fills, { onRow: (r) => openMarket(r.market_id), emptyText: "No fills yet in " + data.mode + " mode." })));
  root.appendChild(panel("Open holds — net P&L", table([
    { label: "Market", cls: "q", render: (r) => marketLink(r) },
    { label: "Side", render: (r) => r.side },
    { label: "Cost", num: true, render: (r) => mana(r.cost_basis, 1) },
    { label: "Value", num: true, render: (r) => mana(r.value, 1) },
    { label: "Net P&L", num: true, cls: (r) => tone(r.net_pnl), render: (r) => signed(r.net_pnl) },
    { label: "Bought", num: true, render: (r) => mana(r.bought, 1) },
    { label: "Sold", num: true, render: (r) => mana(r.sold, 1) },
    { label: "Fills", num: true, render: (r) => String(r.n_fills || 0) },
    { label: "Category", render: (r) => r.category || "-" },
  ], data.open_holds, { onRow: (r) => openMarket(r.market_id), emptyText: "No open holds." })));
  root.appendChild(panel("Fully sold / resolved — net profit", table([
    { label: "Market", cls: "q", render: (r) => marketLink(r) },
    { label: "Side", render: (r) => r.side },
    { label: "Outcome", render: (r) => (r.status === "resolved" ? "resolved " + (r.resolution || "") : "sold off") },
    { label: "Bought", num: true, render: (r) => mana(r.bought, 1) },
    { label: "Sold / payout", num: true, render: (r) => mana(isNum(r.payout) ? r.payout : r.sold, 1) },
    { label: "Net profit", num: true, cls: (r) => tone(r.net_pnl), render: (r) => signed(r.net_pnl, 1) },
    { label: "Fills", num: true, render: (r) => String(r.n_fills || 0) },
    { label: "Closed", num: true, render: (r) => ago(r.closed_ts) },
  ], data.closed_trades, { onRow: (r) => openMarket(r.market_id), emptyText: "No fully closed trades yet." })));
  return root;
}

async function viewOpportunities() {
  const query = state.oppStatus ? "?status=" + encodeURIComponent(state.oppStatus) : "";
  const [data, pending, scanner] = await Promise.all([api("/api/opportunities" + query), api("/api/opportunities?status=pending_approval"), api("/api/markets?limit=40")]);
  const root = h("div", {});
  const decide = async (row, verb) => {
    const result = await act(`/api/opportunities/${row.id}/${verb}`, {}, null);
    if (!result) return;
    if (verb === "approve") toast(result.executed ? `Filled ${mana(result.filled_amount, 1)} mana at ${pct(result.avg_price, 1)}` : "Not executed: " + (result.reason || result.status), result.executed ? "ok" : "error");
    else toast("Declined", "ok");
    refresh();
  };
  const cols = [
    { label: "When", render: (r) => ago(r.ts) },
    { label: "Market", cls: "q", render: (r) => marketLink(r) },
    { label: "Action", render: (r) => (r.kind === "sell" ? "Sell " : "Buy ") + r.side },
    { label: "Market", num: true, title: "Market probability of YES when evaluated", render: (r) => pct(r.market_prob, 0) },
    { label: "Estimate", num: true, title: "Our probability of YES, plus or minus one sigma", render: (r) => pct(r.est_prob, 0) + " \u00b1" + (r.sigma * 100).toFixed(0) },
    { label: "Edge", num: true, render: (r) => pct(r.edge, 1) },
    { label: "EV / mana", num: true, title: "Conservative expected value per mana staked", render: (r) => (r.ev_conservative ? spct(r.ev_conservative, 1) : "-") },
    { label: "Amount", num: true, render: (r) => (r.approved_amount || r.proposed_amount ? mana(r.approved_amount || r.proposed_amount) : "-") },
  ];
  root.appendChild(panel("Waiting for your approval (" + data.approval_mode + " approval in " + data.mode + " mode)", table([
    ...cols,
    { label: "Expires", num: true, render: (r) => until(r.expires_ts) },
    { label: "", render: (r) => h("div", { class: "row" }, h("button", { class: "btn primary small", type: "button", text: "Approve", onclick: () => decide(r, "approve") }), h("button", { class: "btn small", type: "button", text: "Decline", onclick: () => decide(r, "reject") })) },
  ], pending.opportunities, { onRow: (r) => openMarket(r.market_id), emptyText: data.approval_mode === "auto" ? "Approval mode is automatic: trades that pass every risk check are placed without waiting." : "Nothing is waiting." })));

  const filter = h("select", { onchange: (event) => { state.oppStatus = event.target.value; refresh(); } },
    ["", "executed", "pending_approval", "blocked", "rejected", "failed", "expired", "declined"].map((s) => h("option", { value: s, text: s ? words(s) : "latest per market", selected: s === state.oppStatus })));
  root.appendChild(panel("Evaluated markets",
    h("div", { class: "row gap" }, h("span", { class: "muted", text: "Show" }), h("div", {}, filter)),
    table([...cols, { label: "Result", render: (r) => tag(r.status) }, { label: "Why", cls: "q small muted", render: (r) => words(r.reason) }], data.opportunities, { onRow: (r) => openMarket(r.market_id), emptyText: "No markets have been evaluated yet." })));

  root.appendChild(panel("Scanner: top candidates (" + mana(scanner.counts.eligible) + " eligible of " + mana(scanner.counts.tracked) + " tracked)", table([
    { label: "Market", cls: "q", render: (r) => marketLink(r, r.id) },
    { label: "Price", num: true, render: (r) => pct(r.prob, 0) },
    { label: "Estimate", num: true, render: (r) => (isNum(r.est_prob) && r.research_tier > 0 ? pct(r.est_prob, 0) : "-") },
    { label: "Liquidity", num: true, render: (r) => mana(r.total_liquidity) },
    { label: "24h volume", num: true, render: (r) => mana(r.volume_24h) },
    { label: "Traders", num: true, render: (r) => mana(r.unique_bettors) },
    { label: "Closes", num: true, render: (r) => until(r.close_time) },
    { label: "Category", render: (r) => r.category },
    { label: "Flags", render: (r) => (r.flags || []).map((f) => tag(f, "warning")) },
  ], scanner.markets, { onRow: (r) => openMarket(r.id), emptyText: "The scanner has not run yet." }),
  scanner.ineligible_reasons.length ? h("p", { class: "muted small", text: "Excluded: " + scanner.ineligible_reasons.map((r) => `${words(r.reason)} (${r.n})`).join(", ") }) : null));
  return root;
}

async function viewPerformance() {
  const [p, bt] = await Promise.all([api("/api/performance"), api("/api/backtest")]);
  const root = h("div", {});
  const t = p.trading.closed, f = p.forecast.overall;
  root.appendChild(note(p.trading.verdict, true));
  root.appendChild(h("div", { class: "grid cards" },
    card("Closed positions", String(t.n), t.wins + " profitable"),
    card("Win rate", pct(t.win_rate, 0)),
    card("Staked", mana(t.staked)),
    card("Realised P&L", signed(t.pnl, 1), null, tone(t.pnl)),
    card("Return on stake", spct(t.roi), t.roi_ci95 ? "95% interval " + spct(t.roi_ci95[0], 0) + " to " + spct(t.roi_ci95[1], 0) : "interval needs 10+ closed positions", tone(t.roi)),
    card("LLM spend", "$" + num(p.llm_total_usd, 2), "all time"),
  ));
  const groupTable = (groups, label) => table([
    { label, render: (r) => r[0] }, { label: "Closed", num: true, render: (r) => r[1].n }, { label: "Win rate", num: true, render: (r) => pct(r[1].win_rate, 0) },
    { label: "Staked", num: true, render: (r) => mana(r[1].staked) }, { label: "P&L", num: true, cls: (r) => tone(r[1].pnl), render: (r) => signed(r[1].pnl, 1) }, { label: "Return", num: true, render: (r) => spct(r[1].roi) },
  ], Object.entries(groups), { emptyText: "No closed positions yet." });
  root.appendChild(h("div", { class: "grid two" }, panel("By strategy", groupTable(p.trading.by_strategy, "Strategy")), panel("By category", groupTable(p.trading.by_category, "Category"))));

  const scoreTable = (groups, label) => table([
    { label, render: (r) => r[0] }, { label: "Markets", num: true, render: (r) => r[1].n },
    { label: "Our Brier", num: true, render: (r) => num(r[1].brier_ours, 4) }, { label: "Market Brier", num: true, render: (r) => num(r[1].brier_market, 4) },
    { label: "Difference", num: true, cls: (r) => tone(-r[1].brier_diff), render: (r) => (isNum(r[1].brier_diff) ? (r[1].brier_diff > 0 ? "+" : "") + r[1].brier_diff.toFixed(4) : "-") },
    { label: "Verdict", render: (r) => r[1].verdict || "-" },
  ], Object.entries(groups), { emptyText: "No researched market has resolved yet." });
  root.appendChild(h("div", { class: "grid two" },
    panel("Forecast accuracy against the market price",
      f.n ? kv([
        ["Resolved markets scored", String(f.n)],
        ["Brier score, ours", num(f.brier_ours, 4)], ["Brier score, market price", num(f.brier_market, 4)],
        ["Difference (negative is better)", (f.brier_diff > 0 ? "+" : "") + num(f.brier_diff, 4) + (f.brier_diff_ci95 ? `  (95% interval ${num(f.brier_diff_ci95[0], 4)} to ${num(f.brier_diff_ci95[1], 4)})` : "")],
        ["Log loss, ours / market", num(f.log_loss_ours, 4) + " / " + num(f.log_loss_market, 4)],
        isNum(f.brier_llm_alone) ? ["Brier score, LLM estimate alone", num(f.brier_llm_alone, 4)] : null,
        ["Verdict", f.verdict],
      ]) : empty("No researched market has resolved yet. Each market is scored once, on its first researched estimate, against the market price at that moment."),
      h("h3", { text: "By research depth" }), scoreTable(p.forecast.by_tier, "Tier"),
      h("h3", { text: "By category" }), scoreTable(p.forecast.by_category, "Category")),
    panel("Calibration of our estimates", calibrationChart(p.forecast.calibration), h("p", { class: "muted small", text: "Each dot is a band of forecasts: horizontal is what we predicted, vertical is how often it happened. Dots on the diagonal are well calibrated. Dot size is the number of markets." })),
  ));

  const ex = p.execution || {};
  root.appendChild(h("div", { class: "grid two" },
    panel("Execution quality", kv([
      ["Filled buy orders", String(ex.n || 0)], ["Mana filled", mana(ex.filled)], ["Partial fills", String(ex.partial || 0)],
      ["Average price paid vs expected", isNum(ex.avg_slippage) ? spct(ex.avg_slippage, 2) + " points" : "-"], ["Fees paid", mana(ex.fees, 2)],
    ])),
    panel("LLM usage by day", table([
      { label: "Day", render: (r) => day(r.day) }, { label: "Calls", num: true, render: (r) => r.calls }, { label: "Failed", num: true, render: (r) => r.failed },
      { label: "Tokens in", num: true, render: (r) => mana(r.tokens_in) }, { label: "Tokens out", num: true, render: (r) => mana(r.tokens_out) }, { label: "Cost", num: true, render: (r) => "$" + num(r.usd, 3) },
    ], p.llm_usage, { emptyText: "No LLM calls yet." })),
  ));

  root.appendChild(panel("Resolved markets and what happened", table([
    { label: "Market", cls: "q", render: (r) => marketLink(r) }, { label: "Resolved", render: (r) => r.resolution },
    { label: "Our estimate", num: true, render: (r) => pct((r.review || {}).est_prob, 0) }, { label: "Market then", num: true, render: (r) => pct((r.review || {}).market_prob_at_estimate, 0) },
    { label: "Beat market", render: (r) => ((r.review || {}).beat_market === undefined ? "-" : r.review.beat_market ? "yes" : "no") },
    { label: "Paper P&L", num: true, cls: (r) => tone((r.review || {}).paper_pnl), render: (r) => signed((r.review || {}).paper_pnl, 1) },
    { label: "Review", render: (r) => tag((r.review || {}).verdict || "unknown", (r.review || {}).verdict === "win" ? "win" : "") },
  ], p.resolutions, { onRow: (r) => openMarket(r.market_id), emptyText: "Nothing has resolved yet." })));

  if (bt.available) {
    const s = bt.study, models = s.models.tradeable_snapshots || s.models.all_test_snapshots;
    root.appendChild(panel("Historical backtest (statistical models only)",
      note(`${mana(s.data.markets)} resolved markets, out-of-sample ${s.window.first_test} to ${s.window.last_test}. The LLM research signal cannot be backtested honestly (a model may already know how past questions resolved), so this says nothing about it either way.`),
      h("h3", { text: "Can a statistical model beat the market price? (markets the bot would trade)" }),
      table([
        { label: "Model", render: (r) => r[0] }, { label: "Brier", num: true, render: (r) => num(r[1].brier, 4) },
        { label: "vs market", num: true, render: (r) => (r[1].brier_vs_market > 0 ? "+" : "") + num(r[1].brier_vs_market, 4) },
        { label: "95% interval", num: true, render: (r) => num(r[1].brier_vs_market_ci95[0], 4) + " to " + num(r[1].brier_vs_market_ci95[1], 4) },
        { label: "Better than market?", render: (r) => (r[0] === "market" ? "-" : r[1].better_than_market ? "yes" : "no") },
      ], Object.entries(models)),
      h("h3", { text: "Simulated trading, confirmation period" }),
      table([
        { label: "Configuration", render: (r) => r.name }, { label: "Trades", num: true, render: (r) => r.confirmation.n_trades },
        { label: "Staked", num: true, render: (r) => mana(r.confirmation.staked) }, { label: "Profit", num: true, cls: (r) => tone(r.confirmation.profit), render: (r) => signed(r.confirmation.profit) },
        { label: "Return on stake", num: true, render: (r) => spct(r.confirmation.roi) },
        { label: "95% interval", num: true, render: (r) => (r.confirmation.roi_ci95 ? spct(r.confirmation.roi_ci95[0], 0) + " to " + spct(r.confirmation.roi_ci95[1], 0) : "-") },
      ], s.strategies)));
  }
  return root;
}

async function viewResearch() {
  if (state.market) return viewMarket(state.market);
  const data = await api("/api/research");
  return panel("Recent research", table([
    { label: "When", render: (r) => ago(r.ts) },
    { label: "Market", cls: "q", render: (r) => marketLink(r) },
    { label: "Depth", render: (r) => (r.tier === 2 ? "deep" : "screen") },
    { label: "Market then", num: true, render: (r) => pct(r.market_prob, 0) },
    { label: "Research says", num: true, render: (r) => (r.status === "ok" ? pct(r.prob, 0) : "-") },
    { label: "Range", num: true, render: (r) => (isNum(r.prob_low) ? pct(r.prob_low, 0) + " to " + pct(r.prob_high, 0) : "-") },
    { label: "Evidence", num: true, title: "0 to 1: how well-sourced the analysis is", render: (r) => num(r.evidence_quality, 2) },
    { label: "Cost", num: true, render: (r) => "$" + num(r.cost_usd, 3) },
    { label: "", render: (r) => [r.injection_suspected ? tag("injection suspected", "error") : null, r.status !== "ok" ? tag(r.status, "error") : null] },
    { label: "Summary", cls: "q small muted", render: (r) => r.summary || r.error || "" },
  ], data.research, { onRow: (r) => openMarket(r.market_id), emptyText: "No research has been run yet." }));
}

async function viewMarket(marketId) {
  const d = await api("/api/research/" + encodeURIComponent(marketId));
  const m = d.market, est = d.estimates[0], rec = d.research.find((r) => r.status === "ok") || d.research[0];
  const root = h("div", {});
  root.appendChild(h("div", { class: "row gap" }, h("button", { class: "btn small", type: "button", text: "\u2190 All research", onclick: () => { state.market = null; refresh(); } })));
  root.appendChild(panel(null, h("h2", {}, h("a", { href: m.url, text: m.question })), kv([
    ["Market price", pct(m.prob, 1) + "  (updated " + ago(m.price_ts) + ")"],
    est ? ["Our estimate", pct(est.prob, 1) + "  \u00b1" + (est.sigma * 100).toFixed(1) + " points  (" + ago(est.ts) + ")"] : null,
    ["Closes", m.close_time ? day(m.close_time) + "  (" + until(m.close_time) + ")" : "-"],
    ["Liquidity / volume / traders", mana(m.total_liquidity) + " / " + mana(m.volume) + " / " + mana(m.unique_bettors)],
    ["Category / cluster", m.category + " / " + (m.cluster_id || "-")],
    ["Tradeable by the bot", m.eligible ? "yes" : "no: " + words(m.ineligible_reason)],
    m.flags.length ? ["Flags", m.flags.map((f) => tag(f, "warning"))] : null,
    d.resolution ? ["Resolved", d.resolution.resolution + (d.resolution.review && d.resolution.review.verdict ? "  (" + words(d.resolution.review.verdict) + ")" : "")] : null,
  ])));
  if (d.price_history.length > 1) root.appendChild(panel("Price history seen by the bot", lineChart([{ points: d.price_history.map((p) => [p.ts, p.prob]) }], { format: (v) => (v * 100).toFixed(1) + "%", min: 0, max: 1 })));

  if (est) {
    const c = est.components || {};
    root.appendChild(panel("How the estimate was built", kv([
      ["Starting point (market price)", pct(est.market_prob, 1)],
      c.data ? ["External data (" + words(c.data.source) + ")", pct(c.data.prob, 1) + ", weight " + num(c.data.weight, 2) + ", match " + num(c.data.match_score, 2) + (c.data.external_question ? "  — " + c.data.external_question : "")] : null,
      c.data && c.data.url ? ["External market", h("a", { href: c.data.url, target: "_blank", rel: "noopener noreferrer", text: c.data.url })] : null,
      c.llm ? ["Research estimate", pct(c.llm.prob, 1) + ", weight " + num(c.llm.weight, 2) + (c.llm.ignored ? "  (ignored: " + words(c.llm.ignored) + ")" : "")] : null,
      c.stat ? ["Statistical model", pct(c.stat.prob, 1) + ", weight " + num(c.stat.weight, 2) + "  (" + c.stat.version + ")"] : null,
      ["Blended estimate", pct(est.prob, 1) + "  (range " + pct(est.prob_low, 0) + " to " + pct(est.prob_high, 0) + ")"],
      ["Model version", est.model_version],
    ]), h("h3", { text: "Assumptions" }), list(est.assumptions)));
  }

  if (rec) {
    const a = rec.analysis || {}, sources = Object.fromEntries((rec.sources || []).map((s) => [s.id, s]));
    root.appendChild(panel((rec.tier === 2 ? "Deep research" : "Screening research") + ", " + ago(rec.ts) + (rec.model ? " (" + rec.model + ")" : ""),
      rec.injection_suspected ? note("This market's content looked like an attempt to instruct the model. The research is recorded but given zero weight, and the market cannot be traded on it.", true) : null,
      rec.status !== "ok" ? note("Research failed: " + (rec.error || rec.status), true) : null,
      h("p", { text: rec.summary || "" }),
      kv([
        ["Independent probability", pct(rec.prob, 1) + (isNum(rec.prob_low) ? "  (range " + pct(rec.prob_low, 0) + " to " + pct(rec.prob_high, 0) + ")" : "")],
        rec.sample_probs && rec.sample_probs.length > 1 ? ["Separate runs", rec.sample_probs.map((x) => pct(x, 0)).join(", ")] : null,
        ["Evidence quality", num(rec.evidence_quality, 2) + " of 1"],
        ["Resolution criteria as understood", a.resolution_criteria || "-"],
        ["Ambiguity in the criteria", a.ambiguity || "-"],
        a.reference_class ? ["Reference class", a.reference_class + (isNum(a.base_rate) ? "  (base rate " + pct(a.base_rate, 0) + ")" : "")] : null,
        rec.changes && !rec.changes.first_record ? ["Since the previous record", "estimate " + spct(rec.changes.prob_change, 1) + ", market " + spct(rec.changes.market_prob_change, 1) + ", " + (rec.changes.new_source_count || 0) + " new sources"] : null,
      ]),
      h("h3", { text: "Evidence" }),
      h("p", { class: "muted small", text: "The class is assigned by code from what each claim actually cites: verified needs two independent reliable outlets; reported needs one real source; anything citing nothing is speculation or background and never counts as fact." }),
      table([
        { label: "Class", render: (e) => tag(e.class) }, { label: "Points to", render: (e) => e.direction },
        { label: "Claim", cls: "q", render: (e) => e.claim },
        { label: "Sources", cls: "small", render: (e) => (e.source_ids || []).map((id) => (sources[id] ? h("div", {}, h("a", { href: sources[id].url, text: sources[id].domain || id })) : id)) },
      ], rec.evidence, { emptyText: "The analysis cited no evidence." }),
      h("div", { class: "grid two" },
        h("div", {}, h("h3", { text: "Arguments for YES" }), list(a.arguments_yes)), h("div", {}, h("h3", { text: "Arguments for NO" }), list(a.arguments_no)),
        h("div", {}, h("h3", { text: "Unknowns" }), list(a.unknowns)), h("div", {}, h("h3", { text: "Contradictions between sources" }), list(a.contradictions))),
      h("h3", { text: "Sources consulted" }),
      table([
        { label: "", render: (s) => s.id }, { label: "Type", render: (s) => s.kind }, { label: "Title", cls: "q", render: (s) => h("a", { href: s.url, text: s.title || s.url }) },
        { label: "Outlet", render: (s) => s.domain }, { label: "Reliability", num: true, render: (s) => num(s.reliability, 2) }, { label: "Published", num: true, render: (s) => (s.published_ts ? day(s.published_ts) : "-") },
      ], rec.sources, { emptyText: "No sources were retrieved." })));
  } else {
    root.appendChild(panel("Research", empty("This market has not been researched.")));
  }
  root.appendChild(panel("Orders in this market", table([
    { label: "When", render: (o) => stamp(o.created_ts) }, { label: "Ledger", render: (o) => o.mode }, { label: "Action", render: (o) => o.kind + " " + o.side },
    { label: "Filled", num: true, render: (o) => mana(o.filled_amount, 1) }, { label: "Shares", num: true, render: (o) => mana(o.filled_shares, 1) },
    { label: "Avg price", num: true, render: (o) => pct(o.avg_price, 1) }, { label: "Status", render: (o) => tag(o.status) },
  ], d.orders, { emptyText: "No orders." })));
  return root;
}

async function viewRisk() {
  const r = await api("/api/risk");
  const c = r.concentration, mc = r.monte_carlo, root = h("div", {});
  root.appendChild(note("Correlations here are assumed, not measured (same event 0.80, same category 0.25, otherwise 0.05), and every correlation is treated as positive between losses. Win probabilities are current market prices, not the bot's own estimates."));
  root.appendChild(h("div", { class: "grid cards" },
    card("Capital at risk", mana(c.at_risk), pct(r.net_worth ? c.at_risk / r.net_worth : null) + " of net worth"),
    card("Positions", String(c.positions), "effectively " + num(c.effective_positions, 1) + " equal-sized"),
    card("Independent bets", num(c.effective_independent_bets, 1), "after assumed correlation"),
    card("95% loss (VaR)", mana(mc.var_95), pct(mc.var_95_frac) + " of net worth", "bad"),
    card("Average of worst 5%", mana(mc.cvar_95), pct(mc.cvar_95_frac) + " of net worth", "bad"),
    card("Chance of losing 10%+", pct(mc.prob_loss_over_10pct), "if everything ran to resolution"),
  ));
  const top = (label, t) => (t ? [label, `${t.name}: ${mana(t.at_risk)} (${pct(t.share_of_net_worth)} of net worth)`] : null);
  root.appendChild(h("div", { class: "grid two" },
    panel("What-if scenarios", table([
      { label: "Scenario", render: (s) => s.scenario }, { label: "Loss", num: true, cls: "bad", render: (s) => mana(s.loss) },
      { label: "Of net worth", num: true, render: (s) => pct(s.loss_frac) }, { label: "Detail", cls: "small muted q", render: (s) => s.detail },
    ], r.scenarios, { emptyText: "No open positions." })),
    panel("Concentration", kv([top("Largest market", c.top_market), top("Largest event cluster", c.top_cluster), top("Largest category", c.top_category)]),
      mc.sims ? h("div", {}, h("h3", { text: "Simulated outcome if every position ran to resolution" }), kv([
        ["Simulations", mana(mc.sims)], ["Typical swing (1 s.d.)", mana(mc.std_pnl)], ["99% loss (VaR)", mana(mc.var_99) + "  (" + pct(mc.var_99_frac) + ")"],
        ["Worst simulated", mana(mc.worst_simulated)], ["5th / 50th / 95th percentile", [5, 50, 95].map((q) => signed(mc.percentiles[q])).join(" / ")],
      ])) : null),
  ));
  return root;
}

async function viewSystem() {
  const [status, cfg, models, events, audit] = await Promise.all([api("/api/status"), api("/api/config"), api("/api/models"), api("/api/events?limit=80"), api("/api/audit?limit=80")]);
  const root = h("div", {});
  const live = status.mode === "live", cycle = status.last_cycle || {}, scan = status.last_scan || {};
  const refreshAfter = async (promise) => { if (await promise) refresh(); };

  // -- controls
  const goLive = async () => {
    const phrase = await ask({ title: "Enable live trading", text: `This places real orders with real mana on your Manifold account. Type the phrase exactly to confirm: ${status.live_confirm_phrase}`, input: true, placeholder: status.live_confirm_phrase, okLabel: "Enable live trading", danger: true });
    if (phrase === null) return;
    refreshAfter(act("/api/mode", { body: { mode: "live", confirmation: phrase } }, "Live trading enabled"));
  };
  root.appendChild(panel("Controls",
    h("div", { class: "row gap" },
      h("button", { class: "btn", type: "button", text: "Run a cycle now", disabled: status.cycle_running, onclick: () => refreshAfter(act("/api/cycle", {}, "Cycle started")) }),
      status.pause.active
        ? h("button", { class: "btn", type: "button", text: "Resume new entries", onclick: () => refreshAfter(act("/api/pause/release", {}, "Resumed")) })
        : h("button", { class: "btn", type: "button", text: "Pause new entries", onclick: () => refreshAfter(act("/api/pause", { body: { reason: "paused from the dashboard" } }, "Paused")) }),
      h("button", { class: "btn", type: "button", text: "Reset drawdown high-water mark", onclick: async () => { if (await ask({ title: "Reset the drawdown peak?", text: "Drawdown will be measured from the current net worth. Do this only after reviewing why the limit was hit.", okLabel: "Reset" })) refreshAfter(act("/api/risk/reset-peak", {}, "Peak reset")); } }),
      live
        ? h("button", { class: "btn primary", type: "button", text: "Switch to paper trading", onclick: () => refreshAfter(act("/api/mode", { body: { mode: "paper" } }, "Switched to paper trading")) })
        : h("button", { class: "btn danger", type: "button", text: "Enable live trading...", disabled: !status.live.armed, onclick: goLive })),
    live ? note("Live trading is on. Orders use real mana.", true)
      : note(status.live.armed ? "Live trading is armed in the environment but not enabled. Enabling it also needs the typed confirmation phrase." : "Live trading is locked: MANABOT_LIVE_ARMED is not set in the environment, so it cannot be enabled from here.")));

  // -- status
  root.appendChild(h("div", { class: "grid two" },
    panel("Status", kv([
      ["Mode", status.mode + " (" + status.approval_mode + " approval)"],
      ["Manifold API", (status.api.consecutive_failures ? status.api.consecutive_failures + " consecutive failures" : "healthy") + (status.api.last_error ? ", last error: " + status.api.last_error : "")],
      ["Last cycle", cycle.cycle_id ? `${ago(cycle.started_ts)}, ${cycle.seconds}s: data ${cycle.data_signals || 0}, researched ${cycle.researched}, signals ${cycle.signals}, executed ${cycle.executed}, queued ${cycle.queued}, blocked ${cycle.blocked}, exits ${cycle.exits}` : "none yet"],
      cycle.error ? ["Last cycle error", cycle.error] : null,
      cycle.halts && cycle.halts.length ? ["Halts last cycle", cycle.halts.join("; ")] : null,
      ["Last scan", scan.ts ? `${ago(scan.ts)}: ${mana(scan.fetched)} fetched, ${mana(scan.eligible)} eligible, ${mana(scan.flagged)} flagged` : "none yet"],
      ["Data signals", status.data && status.data.enabled ? [
          status.data.polymarket ? "Polymarket" : null,
          status.data.kalshi ? "Kalshi" : null,
          status.data.asset_prices ? "asset prices" : null,
          status.data.sportsbook ? "sportsbooks" : "sportsbooks off (no ODDS_API_KEY)",
        ].filter(Boolean).join(", ") : "disabled"],
      ["LLM research", status.research.available ? `${status.research.provider}: $${num(status.research.spend_today.usd, 3)} and ${status.research.spend_today.calls} calls today; $${num(status.research.usd_left, 2)} and ${status.research.calls_left} calls left` : "off (optional)"],
      ["Models", "ensemble " + status.models.ensemble + ", statistical " + (status.models.stat || "off")],
      ["Secrets set", Object.entries(cfg.config.secrets).map(([k, v]) => words(k) + ": " + (v ? "yes" : "no")).join(", ")],
    ])),
    panel("Model versions",
      h("div", { class: "row gap" },
        h("button", { class: "btn small", type: "button", text: "Propose research weights from results", onclick: async () => { const r = await act("/api/models/propose", {}, null); if (r) { toast(r.proposed ? "Registered candidate " + r.version : "No proposal: " + r.reason, r.proposed ? "ok" : ""); refresh(); } } }),
        h("button", { class: "btn small", type: "button", text: "Roll back ensemble", onclick: () => refreshAfter(act("/api/models/ensemble/rollback", {}, "Rolled back")) }),
        h("button", { class: "btn small", type: "button", text: "Turn statistical model off", onclick: () => refreshAfter(act("/api/models/stat/deactivate", {}, "Statistical model off")) })),
      h("p", { class: "muted small", text: "Active ensemble: " + models.active_ensemble.version + ". Candidates do nothing until activated; activation is recorded and reversible." }),
      table([
        { label: "Version", render: (m) => m.version }, { label: "Kind", render: (m) => m.kind }, { label: "Status", render: (m) => tag(m.status) }, { label: "Created", render: (m) => day(m.created_ts) },
        { label: "Notes", cls: "small muted q", render: (m) => m.notes }, { label: "", render: (m) => (m.status === "active" ? null : h("button", { class: "btn small", type: "button", text: "Activate", onclick: async () => { if (await ask({ title: "Activate " + m.version + "?", text: "This changes how estimates are produced from the next cycle on. It can be rolled back.", okLabel: "Activate" })) refreshAfter(act(`/api/models/${encodeURIComponent(m.version)}/activate`, {}, "Activated")); } })) },
      ], models.models, { emptyText: "Only the built-in defaults exist." })),
  ));

  // -- configuration
  const changes = {};
  const saveBtn = h("button", { class: "btn primary", type: "button", text: "Save changes", disabled: true, onclick: async () => {
    const result = await act("/api/config", { method: "PUT", body: { changes } }, "Settings saved");
    if (result) refresh();
  } });
  const fieldInput = (section, f) => {
    const record = (value, el) => {
      (changes[section] = changes[section] || {})[f.name] = value;
      el.classList.add("changed");
      saveBtn.disabled = false;
    };
    if (f.kind === "boolean") return h("select", { onchange: (e) => record(e.target.value === "true", e.target) }, [true, false].map((v) => h("option", { value: String(v), text: v ? "yes" : "no", selected: f.value === v })));
    if (f.kind === "choice") return h("select", { onchange: (e) => record(e.target.value, e.target) }, f.choices.map((v) => h("option", { value: v, text: v, selected: f.value === v })));
    if (f.kind === "list") return h("input", { type: "text", value: (f.value || []).join(", "), oninput: (e) => record(e.target.value.split(",").map((s) => s.trim()).filter(Boolean), e.target) });
    if (f.kind === "string") return h("input", { type: "text", value: f.value, oninput: (e) => record(e.target.value, e.target) });
    return h("input", { type: "number", step: "any", value: f.value === null ? "" : f.value, placeholder: f.nullable ? "not set" : "", oninput: (e) => {
      const raw = e.target.value.trim();
      record(raw === "" ? null : f.kind === "integer" ? parseInt(raw, 10) : parseFloat(raw), e.target);
    } });
  };
  const bounds = (b) => {
    const parts = [];
    if (b.ge !== undefined) parts.push("min " + b.ge); if (b.gt !== undefined) parts.push("above " + b.gt);
    if (b.le !== undefined) parts.push("max " + b.le); if (b.lt !== undefined) parts.push("below " + b.lt);
    return parts.length ? " [" + parts.join(", ") + "]" : "";
  };
  root.appendChild(panel("Settings",
    note("Bounds in brackets are hard limits built into the program. A value outside them is refused here, in the environment, and everywhere else; no model output can change them. Every change is written to the audit log."),
    Object.entries(cfg.editable).map(([section, fields]) => h("div", {}, h("h3", { text: words(section) }), h("div", { class: "form-grid" }, fields.map((f) => [
      h("label", { text: words(f.name) }), h("div", {}, fieldInput(section, f)), h("div", { class: "desc", text: (f.description || "") + bounds(f.bounds) + (JSON.stringify(f.value) !== JSON.stringify(f.default) ? "  (default " + JSON.stringify(f.default) + ")" : "") }),
    ])), h("p", {}))),
    h("div", { class: "row" }, saveBtn, h("button", { class: "btn", type: "button", text: "Restore all defaults", onclick: async () => { if (await ask({ title: "Restore default settings?", text: "Every setting changed from the dashboard goes back to its configured default.", okLabel: "Restore" })) refreshAfter(act("/api/config/reset", {}, "Defaults restored")); } }))));

  // -- logs
  const details = (obj) => h("pre", { class: "json", text: obj && Object.keys(obj).length ? JSON.stringify(obj) : "" });
  root.appendChild(h("div", { class: "grid two" },
    panel("Events", table([
      { label: "When", render: (e) => stamp(e.ts) }, { label: "", render: (e) => tag(e.level) }, { label: "Part", render: (e) => e.component },
      { label: "Message", cls: "q", render: (e) => [e.message, details(e.data)] },
    ], events.events, { emptyText: "No events yet." })),
    panel("Audit log (append-only)", table([
      { label: "When", render: (a) => stamp(a.ts) }, { label: "Who", render: (a) => a.actor }, { label: "Action", render: (a) => a.action }, { label: "Details", cls: "q", render: (a) => details(a.details) },
    ], audit.audit, { emptyText: "Nothing recorded yet." })),
  ));
  return root;
}

// ---------------------------------------------------------------- shell
const VIEWS = { overview: viewOverview, positions: viewPositions, transactions: viewTransactions, opportunities: viewOpportunities, performance: viewPerformance, research: viewResearch, risk: viewRisk, system: viewSystem };
const AUTO_REFRESH = new Set(["overview", "positions", "transactions", "opportunities", "risk"]);
let renderSeq = 0;

function openMarket(marketId) {
  state.market = marketId;
  setTab("research");
}
function setTab(tab) {
  state.tab = tab;
  for (const button of document.querySelectorAll("#tabs button")) button.classList.toggle("active", button.dataset.tab === tab);
  window.scrollTo(0, 0);
  $("view").replaceChildren(empty("Loading..."));
  refresh();
}
async function refresh() {
  const seq = ++renderSeq;
  refreshHeader();
  try {
    const node = await VIEWS[state.tab]();
    if (seq === renderSeq) $("view").replaceChildren(node);
  } catch (error) {
    if (seq !== renderSeq) return;
    if (error.status === 401 && (await askToken())) return refresh();
    $("view").replaceChildren(panel("Could not load this page", h("p", { class: "bad", text: error.message }), h("button", { class: "btn", type: "button", text: "Try again", onclick: refresh })));
  }
}

document.addEventListener("DOMContentLoaded", () => {
  for (const button of document.querySelectorAll("#tabs button")) button.addEventListener("click", () => { if (button.dataset.tab === "research") state.market = null; setTab(button.dataset.tab); });
  $("unlock-btn").addEventListener("click", async () => {
    if (sessionStorage.getItem(TOKEN_KEY)) { sessionStorage.removeItem(TOKEN_KEY); updateUnlock(); toast("Actions locked"); } else if (await askToken()) toast("Actions unlocked for this tab", "ok");
  });
  $("stop-btn").addEventListener("click", async () => {
    const killed = state.status && state.status.kill_switch && state.status.kill_switch.active;
    if (killed) {
      if (await ask({ title: "Release the emergency stop?", text: "The bot will be able to place orders again from the next cycle.", okLabel: "Release" })) { await act("/api/kill/release", {}, "Emergency stop released"); refresh(); }
      return;
    }
    // Stopping is never made harder than one click plus the token.
    if (await act("/api/kill", { body: { reason: "emergency stop pressed on the dashboard" } }, "Emergency stop engaged: no orders will be placed")) refresh();
  });
  updateUnlock();
  refresh();
  state.timer = setInterval(() => { if (document.visibilityState === "visible" && !$("dialog").open) { if (AUTO_REFRESH.has(state.tab)) refresh(); else refreshHeader(); } }, 20000);
});
