// Runs every dashboard view against recorded API responses, using a minimal DOM stand-in.
//
//   node tests/dashboard_smoke.mjs <fixtures.json> <path to app.js>
//
// fixtures.json maps request paths to the JSON the API returned for them. The script fails
// (exit 1) if a view throws, requests something that was not recorded, or renders without
// the text it is expected to contain. It prints each view's text so a person can read it.
import { readFileSync } from "node:fs";
import vm from "node:vm";

const [fixturesPath, appPath] = process.argv.slice(2);
const fixtures = JSON.parse(readFileSync(fixturesPath, "utf8"));
const source = readFileSync(appPath, "utf8");

class Node {}
class Text extends Node {
  constructor(value) { super(); this.value = String(value); }
  get text() { return this.value; }
}
class El extends Node {
  constructor(tag) {
    super();
    this.tag = tag; this.children = []; this.attrs = {}; this.listeners = {}; this.style = {}; this.dataset = {};
    this.className = ""; this.value = ""; this.open = false;
    const self = this;
    this.classList = {
      toggle(name, on) { const has = self.className.split(/\s+/).includes(name); const want = on === undefined ? !has : on; if (want && !has) self.className += " " + name; if (!want && has) self.className = self.className.split(/\s+/).filter((c) => c !== name).join(" "); },
      add(name) { this.toggle(name, true); }, remove(name) { this.toggle(name, false); }, contains(name) { return self.className.split(/\s+/).includes(name); },
    };
  }
  set textContent(value) { this.children = [new Text(value)]; }
  get textContent() { return this.text; }
  set innerHTML(_) { throw new Error("innerHTML must never be assigned in the dashboard"); }
  get text() { return this.children.map((c) => c.text).join(" "); }
  setAttribute(name, value) { this.attrs[name] = String(value); if (name.startsWith("on")) throw new Error("inline event handler attribute: " + name); }
  getAttribute(name) { return this.attrs[name] ?? null; }
  addEventListener(type, fn) { (this.listeners[type] = this.listeners[type] || []).push(fn); }
  removeEventListener() {}
  appendChild(child) { if (!(child instanceof Node)) throw new Error("appendChild of a non-node"); this.children.push(child); return child; }
  replaceChildren(...nodes) { this.children = nodes; }
  closest() { return null; }
  showModal() { this.open = true; }
  close() { this.open = false; }
  focus() {}
  find(pred, out = []) { for (const c of this.children) { if (c instanceof El) { if (pred(c)) out.push(c); c.find(pred, out); } } return out; }
}

const byId = {};
const requested = [];
const context = {
  Node, console, URLSearchParams, encodeURIComponent, JSON, Math, Number, String, Object, Date, Promise, Set, Array, Error, parseInt, parseFloat,
  document: {
    createElement: (tag) => new El(tag), createElementNS: (_, tag) => new El(tag), createTextNode: (text) => new Text(text),
    getElementById: (id) => (byId[id] = byId[id] || new El("#" + id)), querySelectorAll: () => [], addEventListener: () => {}, visibilityState: "visible",
  },
  window: { scrollTo() {} },
  sessionStorage: { store: {}, getItem(k) { return this.store[k] ?? null; }, setItem(k, v) { this.store[k] = String(v); }, removeItem(k) { delete this.store[k]; } },
  setInterval: () => 0, setTimeout: () => 0, clearTimeout: () => {},
  fetch: async (path, options = {}) => {
    requested.push((options.method || "GET") + " " + path);
    const known = Object.prototype.hasOwnProperty.call(fixtures, path);
    return { ok: known, status: known ? 200 : 404, statusText: known ? "OK" : "not recorded: " + path, json: async () => (known ? fixtures[path] : { detail: "not recorded: " + path }) };
  },
};
vm.createContext(context);
vm.runInContext(source, context, { filename: "app.js" });
const run = (code) => vm.runInContext(code, context);

const marketId = fixtures.__market_id;
const checks = [
  ["overview", "viewOverview()", ["Net worth", "Risk limits in use", "Paper trading"]],
  ["positions", "viewPositions()", ["Open positions", "Artemis", "Closed and resolved", "GPT-6"]],
  ["transactions", "viewTransactions()", ["Every transaction", "Open holds", "Fully sold", "Net profit", "Artemis"]],
  ["opportunities", "viewOpportunities()", ["Waiting for your approval", "Approve", "Decline", "Scanner"]],
  ["performance", "viewPerformance()", ["Forecast accuracy against the market price", "Closed positions", "Execution quality"]],
  ["research list", "(state.market = null, viewResearch())", ["Recent research", "Artemis"]],
  ["market detail", `viewMarket(${JSON.stringify(marketId)})`, ["How the estimate was built", "Evidence", "Sources consulted", "speculation", "Arguments for YES", "Tier-2 research weighted", "Deep research"]],
  ["risk", "viewRisk()", ["What-if scenarios", "Every open position resolves against us", "Independent bets"]],
  ["system", "viewSystem()", ["Controls", "Settings", "kelly multiplier", "Audit log", "Live trading is locked", "Model versions"]],
];

let failed = 0;
for (const [name, code, expected] of checks) {
  try {
    const node = await run(code);
    if (!(node instanceof El)) throw new Error("view did not return an element");
    const text = node.text.replace(/\s+/g, " ").trim();
    const missing = expected.filter((want) => !text.includes(want));
    const links = node.find((el) => el.tag === "a" && el.attrs.href !== undefined);
    const badLinks = links.filter((a) => !/^https?:\/\//i.test(a.attrs.href) || a.attrs.rel !== "noopener noreferrer");
    if (missing.length) throw new Error("missing text: " + missing.join(" | "));
    if (badLinks.length) throw new Error("unsafe link: " + badLinks.map((a) => a.attrs.href).join(", "));
    if (/(^|\s)[+-]0(\.0+)?(\s|$)/.test(text)) throw new Error("a value is displayed as a signed zero");
    const offScale = (text.match(/-?\d+(\.\d+)?%/g) || []).filter((v) => parseFloat(v) < -100 || parseFloat(v) > 1000);
    if (offScale.length) throw new Error("implausible percentage on screen: " + offScale.join(", "));
    if (name === "market detail" && (text.match(/-\d+(\.\d+)?%/g) || []).some((v) => text.indexOf(v) < text.indexOf("How the estimate was built") && text.indexOf(v) > text.indexOf("Price history"))) throw new Error("price chart axis goes below 0%");
    console.log(`ok   ${name}: ${text.length} chars, ${node.find(() => true).length} elements, ${links.length} links`);
    console.log("     " + text.slice(0, 700) + (text.length > 700 ? " ..." : ""));
  } catch (error) {
    failed++;
    console.log(`FAIL ${name}: ${error.stack || error}`);
  }
}

// The header: mode badge, stop button and banner come from /api/status.
try {
  await run("refreshHeader()");
  const badge = byId["mode-badge"].text, stop = byId["stop-btn"].text;
  if (!/Paper trading/.test(badge)) throw new Error("mode badge reads: " + badge);
  if (!/Emergency stop/.test(stop)) throw new Error("stop button reads: " + stop);
  console.log(`ok   header: badge "${badge}", stop button "${stop}", banner "${byId["banner"].text}"`);
} catch (error) {
  failed++;
  console.log(`FAIL header: ${error.stack || error}`);
}

// A script-injection attempt in external text must come out as inert text, never as markup.
try {
  const hostile = '<img src=x onerror=alert(1)><script>alert(2)</script>';
  const node = run(`table([{label: "q", render: (r) => marketLink(r)}], [{question: ${JSON.stringify(hostile)}, url: "javascript:alert(3)", market_id: "x"}])`);
  const anchors = node.find((el) => el.tag === "a");
  if (anchors.some((a) => a.attrs.href !== undefined)) throw new Error("a javascript: URL became a link");
  if (node.find((el) => ["img", "script"].includes(el.tag)).length) throw new Error("external text became elements");
  if (!node.text.includes(hostile)) throw new Error("external text was altered instead of shown as text");
  console.log("ok   hostile text is rendered as plain text and its javascript: URL is dropped");
} catch (error) {
  failed++;
  console.log(`FAIL hostile text: ${error.stack || error}`);
}

const unknown = requested.filter((r) => !Object.prototype.hasOwnProperty.call(fixtures, r.split(" ")[1]));
if (unknown.length) { failed++; console.log("FAIL requests with no recorded response: " + [...new Set(unknown)].join(", ")); }
console.log(failed ? `${failed} check(s) failed` : "all dashboard checks passed");
process.exit(failed ? 1 : 0);
