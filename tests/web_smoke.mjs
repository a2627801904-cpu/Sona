#!/usr/bin/env node
/**
 * Web front-end smoke test: execute the REAL app.js / sw.js against a DOM
 * stub and assert zero runtime errors, complete el.* mapping, WS init,
 * token injection, token scrubbing, session reset, in-page auth modal (no
 * native prompt), toast, scroll pill and sw cache policy.
 *
 * Run: node tests/web_smoke.mjs
 */
import fs from "node:fs";
import path from "node:path";
import vm from "node:vm";
import { fileURLToPath } from "node:url";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const html = fs.readFileSync(path.join(ROOT, "app/server/static/index.html"), "utf8");
const appJs = fs.readFileSync(path.join(ROOT, "app/server/static/app.js"), "utf8");
const ids = new Set([...html.matchAll(/id="([^"]+)"/g)].map((m) => m[1]));

let failures = 0;
const check = (name, ok, detail = "") => {
  console.log(`[${ok ? "PASS" : "FAIL"}] ${name}${detail ? " :: " + detail : ""}`);
  if (!ok) failures++;
};

// ------------------------------------------------------------- DOM stub
const wsInstances = [];
const storage = new Map();
const replacedUrls = [];
const timers = [];

function makeClassList(el) {
  const set = new Set();
  return {
    add: (...c) => c.forEach((x) => set.add(x)),
    remove: (...c) => c.forEach((x) => set.delete(x)),
    toggle: (c, force) => {
      const want = force === undefined ? !set.has(c) : !!force;
      if (want) set.add(c); else set.delete(c);
      return want;
    },
    contains: (c) => set.has(c),
    _set: set,
  };
}

function makeEl(id) {
  const el = {
    id,
    textContent: "",
    value: "",
    href: "",
    title: "",
    disabled: false,
    scrollTop: 0,
    scrollHeight: 0,
    clientHeight: 0,
    children: [],
    dataset: {},
    style: { setProperty() {} },
    _listeners: {},
    _html: "",
    onclick: null,
    onchange: null,
    oninput: null,
    onkeydown: null,
    appendChild(c) { this.children.push(c); return c; },
    remove() {},
    focus() {},
    select() {},
    addEventListener(ev, fn) { (this._listeners[ev] ||= []).push(fn); },
    dispatch(ev, arg) { (this._listeners[ev] || []).forEach((fn) => fn(arg)); },
    querySelector(sel) {
      this._q ||= {};
      if (!this._q[sel]) {
        const q = makeEl(id + sel);
        if (sel === ".empty" && !String(this._html).includes("empty")) return null;
        this._q[sel] = q;
      }
      return this._q[sel];
    },
    querySelectorAll() { return []; },
  };
  el.classList = makeClassList(el);
  // className string assignment syncs classList (app.js uses both styles)
  Object.defineProperty(el, "className", {
    get() { return [...el.classList._set].join(" "); },
    set(v) {
      el.classList._set.clear();
      String(v).split(/\s+/).filter(Boolean).forEach((c) => el.classList._set.add(c));
    },
  });
  Object.defineProperty(el, "innerHTML", {
    configurable: true,
    get() { return this._html; },
    set(v) { this._html = String(v); this._q = {}; this.children = []; },
  });
  return el;
}

const elements = new Map();
function byId(id) {
  if (!ids.has(id)) return null;
  if (!elements.has(id)) elements.set(id, makeEl(id));
  return elements.get(id);
}

class FakeWebSocket {
  constructor(url) {
    this.url = url;
    this.readyState = 1;
    this.onopen = null;
    this.onmessage = null;
    this.onclose = null;
    this.onerror = null;
    this.sent = [];
    wsInstances.push(this);
  }
  close() {}
  send(d) { this.sent.push(d); }
}

// fetch stub: programmable responses
let fetchHandler = async () => ({ ok: true, status: 200, json: async () => ({}), statusText: "OK" });

const tabButtons = ["subs", "desk", "conn"].map((t) => {
  const b = makeEl("tab-" + t);
  b.dataset.tab = t;
  return b;
});
const panelEls = ["tab-subs", "tab-desk", "tab-conn"].map((p) => byId(p));

const targetSeg = byId("target-seg");
targetSeg.children = ["中文", "English", "日本語"].map((lang) => {
  const b = makeEl("seg-" + lang);
  b.dataset.lang = lang;
  return b;
});

const docListeners = {};
const sandbox = {
  document: {
    getElementById: byId,
    createElement: () => makeEl("new"),
    querySelectorAll: (sel) => {
      if (sel === ".tab") return tabButtons;
      if (sel === ".panel") return panelEls;
      return [];
    },
    addEventListener(ev, fn) { (docListeners[ev] ||= []).push(fn); },
    dispatch(ev, arg) { (docListeners[ev] || []).forEach((fn) => fn(arg)); },
    documentElement: makeEl("html"),
    visibilityState: "visible",
    body: makeEl("body"),
    execCommand: () => true,
  },
  window: {
    isSecureContext: false,
    matchMedia: () => ({ matches: false }),
    history: { replaceState(_s, _t, url) { replacedUrls.push(url); } },
  },
  location: {
    search: "?token=sekret",
    origin: "http://192.168.3.107:8000",
    protocol: "http:",
    host: "192.168.3.107:8000",
    pathname: "/",
    hash: "",
  },
  localStorage: {
    getItem: (k) => (storage.has(k) ? storage.get(k) : null),
    setItem: (k, v) => storage.set(k, String(v)),
  },
  navigator: {},
  URLSearchParams,
  setTimeout: (fn, ms) => { timers.push({ fn, ms }); return timers.length; },
  clearTimeout: () => {},
  getComputedStyle: () => ({ getPropertyValue: () => "19" }),
  WebSocket: FakeWebSocket,
  fetch: (...args) => fetchHandler(...args),
  prompt: () => { throw new Error("native prompt() must not be used"); },
  alert: () => { throw new Error("native alert() must not be used"); },
  console,
  FormData: class { append() {} },
  Blob: class {},
  DataView,
  ArrayBuffer,
  Int16Array,
};
sandbox.window.AudioContext = undefined;
sandbox.globalThis = sandbox;

// ------------------------------------------------------------- execute
let threw = null;
try {
  vm.runInNewContext(appJs, sandbox, { filename: "app.js" });
} catch (e) {
  threw = e;
}
check("app.js executes with zero runtime errors", threw === null, threw ? `${threw.message}` : "");
if (threw) { console.log(threw.stack); process.exit(1); }

// el mapping completeness
const tableMatch = appJs.match(/const el = \{([\s\S]*?)\n  \};/);
const keys = new Set([...tableMatch[1].matchAll(/(\w+):\s*\$\(/g)].map((m) => m[1]));
const refs = new Set([...appJs.matchAll(/\bel\.(\w+)/g)].map((m) => m[1]));
const missing = [...refs].filter((r) => !keys.has(r));
check("every el.* reference is defined", missing.length === 0, missing.join(","));
const elIds = [...tableMatch[1].matchAll(/\$\("([^"]+)"\)/g)].map((m) => m[1]);
check("every el id exists in HTML", elIds.every((i) => ids.has(i)));
check("btnApplyServer bound", typeof byId("btn-apply-server").onclick === "function");

// no native blocking dialogs anywhere in source
check("no native prompt/alert in app.js", !/\b(prompt|alert)\s*\(/.test(appJs.replace(/askToken|authPrompt|showAuthModal/g, "")));

// WS initialised during boot
check("WebSocket created on init", wsInstances.length >= 1, `count=${wsInstances.length}`);
check("WS url carries token", wsInstances[0]?.url.includes("/ws/subtitles?token=sekret"), wsInstances[0]?.url);

// token scrubbed from URL, persisted
check("history.replaceState scrubbed token", replacedUrls.length === 1 && !String(replacedUrls[0]).includes("token"), JSON.stringify(replacedUrls));
check("token persisted to localStorage", storage.get("livesub_token") === "sekret");

// ------------------------------------------------------- WS event flow
const ws = wsInstances[0];
const dispatch = (obj) => ws.onmessage({ data: JSON.stringify(obj) });
const subsEl = byId("subs");
let emptyResets = 0;
const origDesc = Object.getOwnPropertyDescriptor(subsEl, "innerHTML");
Object.defineProperty(subsEl, "innerHTML", {
  configurable: true,
  get() { return this._html; },
  set(v) {
    this._html = String(v); this._q = {}; this.children = [];
    if (String(v).includes("静候声起")) emptyResets++;
  },
});

const statusMsg = (sid, extra = {}) => ({
  type: "status", session_id: sid, asr_state: "ready", asr_mode: "ja",
  mt_ready: true, modes: ["ja", "en"], presets: [{ name: "p", label: "P", terms: 3 }],
  pipeline: { paused: false, preset: "p" }, ...extra,
});

dispatch(statusMsg("AAA"));
check("modes rendered as seg chips", byId("modes").children.length === 2);
dispatch({ type: "subtitle", id: 1, source: "hello", lang: "en", asr_ms: 12 });
check("subtitle line appended", subsEl.children.length === 1);
dispatch({ type: "translation", id: 1, translation: "你好", mt_ms: 30 });
const lineNode = subsEl.children[0];
check("translation backfilled with fade class", lineNode.querySelector(".dst").textContent === "你好" && lineNode.querySelector(".dst").classList.contains("arrived"));

// P1-12: session change clears
const before = emptyResets;
dispatch(statusMsg("BBB"));
check("new session_id clears subtitle DOM", emptyResets > before, `${before}->${emptyResets}`);
const mid = emptyResets;
dispatch(statusMsg("BBB"));
check("same session_id keeps subtitles", emptyResets === mid);

// pause icon sync
dispatch(statusMsg("BBB", { pipeline: { paused: true, preset: "p" } }));
check("paused shows play icon", byId("ic-play").classList.contains("hidden") === false && byId("ic-pause").classList.contains("hidden") === true);
dispatch(statusMsg("BBB"));

// error state: current mode clickable for retry
let modeCalls = [];
fetchHandler = async (url, opts) => {
  modeCalls.push({ url, body: opts?.body });
  return { ok: true, status: 202, json: async () => ({}), statusText: "Accepted" };
};
dispatch(statusMsg("BBB", { asr_state: "error", asr_error: "boom" }));
const activeChip = byId("modes").children.find((c) => c.classList.contains("active"));
check("error banner shown", byId("banner").textContent.includes("重试"));
activeChip.onclick();
await new Promise((r) => setImmediate(r));
check("error state: clicking current mode retries", modeCalls.some((c) => String(c.url).includes("/api/asr/mode") && String(c.body).includes('"ja"')), JSON.stringify(modeCalls));

// switching disables chips
dispatch(statusMsg("BBB", { asr_state: "switching" }));
check("switching disables all chips", byId("modes").children.every((c) => c.disabled));
dispatch(statusMsg("BBB"));
check("ready re-enables chips", byId("modes").children.every((c) => !c.disabled));// ------------------------------------------------------- scroll pill
// simulate: user scrolled up (not at bottom) with lines present, new line arrives
dispatch({ type: "subtitle", id: 5, source: "seed", lang: "en", asr_ms: 5 });
subsEl.scrollHeight = 1000; subsEl.clientHeight = 300; subsEl.scrollTop = 100;
subsEl.dispatch("scroll");
const latest = byId("btn-latest");
check("scroll-up shows latest pill", !latest.classList.contains("hidden"));
dispatch({ type: "subtitle", id: 2, source: "more", lang: "en", asr_ms: 9 });
check("new line while reading history keeps pill + fresh hint", !latest.classList.contains("hidden") && latest.classList.contains("fresh"));
check("did not yank scroll to bottom", subsEl.scrollTop === 100, `scrollTop=${subsEl.scrollTop}`);
latest.onclick();
check("pill click scrolls to bottom & hides", subsEl.scrollTop === 1000 && latest.classList.contains("hidden"));

// ------------------------------------------------------- toast (no alert)
fetchHandler = async () => ({ ok: false, status: 500, json: async () => ({ detail: "服务器错误" }), statusText: "Internal" });
byId("btn-clear").onclick();
await new Promise((r) => setImmediate(r));
await new Promise((r) => setImmediate(r));
check("failed action surfaces non-blocking toast", !byId("toast").classList.contains("hidden") && byId("toast").textContent.includes("失败"), byId("toast").textContent);

// ------------------------------------------------------- 401 auth modal
let sawAuthHeader = null;
fetchHandler = async (url, opts) => {
  sawAuthHeader = opts?.headers?.Authorization || null;
  if (!sawAuthHeader || !sawAuthHeader.includes("newtok")) {
    return { ok: false, status: 401, json: async () => ({ detail: "unauthorized" }), statusText: "Unauthorized" };
  }
  return { ok: true, status: 200, json: async () => ({ ok: true }), statusText: "OK" };
};
storage.set("livesub_token", "");
// reset state.token via a fresh 401 flow: call pause with old token cleared
const pausePromise = byId("btn-pause").onclick();
await new Promise((r) => setImmediate(r));
const modal = byId("auth-modal");
check("401 opens in-page modal (not prompt)", !modal.classList.contains("hidden"));
byId("auth-input").value = "newtok";
byId("auth-ok").onclick();
await pausePromise;
await new Promise((r) => setImmediate(r));
check("modal closed after confirm", modal.classList.contains("hidden"));
check("retry carried new token", String(sawAuthHeader).includes("newtok"), String(sawAuthHeader));
check("new token persisted", storage.get("livesub_token") === "newtok");

// cancel path resolves false without throwing
fetchHandler = async () => ({ ok: false, status: 401, json: async () => ({ detail: "unauthorized" }), statusText: "Unauthorized" });
const p2 = byId("btn-clear").onclick();
await new Promise((r) => setImmediate(r));
byId("auth-cancel").onclick();
await p2;
await new Promise((r) => setImmediate(r));
check("modal cancel path is non-blocking", modal.classList.contains("hidden"));

// ------------------------------------------------------- desk translate
fetchHandler = async () => ({ ok: true, status: 200, json: async () => ({ translation: "你好世界", latency_ms: 128, glossary_terms: 2 }), statusText: "OK" });
byId("src-text").value = "hello world";
byId("src-text").dispatch("input");
check("char count updates", byId("src-count").textContent === "11", byId("src-count").textContent);
byId("btn-translate").onclick();
await new Promise((r) => setImmediate(r));
await new Promise((r) => setImmediate(r));
check("translate result rendered", byId("desk-out").textContent === "你好世界");
check("latency meta uses ms", byId("desk-meta").textContent.includes("128 ms"));
check("history item added", byId("history-list").children.length === 1);
// Ctrl+Enter submits
let translated = 0;
fetchHandler = async () => { translated++; return { ok: true, status: 200, json: async () => ({ translation: "x", latency_ms: 1 }), statusText: "OK" }; };
byId("src-text").dispatch("keydown", { key: "Enter", ctrlKey: true, preventDefault() {} });
await new Promise((r) => setImmediate(r));
check("Ctrl+Enter submits translate", translated === 1);

// target segmented buttons
const segEn = targetSeg.children.find((b) => b.dataset.lang === "English");
segEn.onclick();
check("target segment switches", segEn.classList.contains("active") && storage.get("livesub_target") === "English");

// ------------------------------------------------------- tab switching
tabButtons[1].onclick();
check("tab switch activates desk panel", tabButtons[1].classList.contains("active") && byId("tab-desk").classList.contains("active") && !byId("tab-subs").classList.contains("active"));
tabButtons[0].onclick();

// ------------------------------------------------------- sw.js policy
const swJs = fs.readFileSync(path.join(ROOT, "app/server/static/sw.js"), "utf8");
const swHandlers = {};
const swSandbox = {
  self: {
    addEventListener: (ev, fn) => { swHandlers[ev] = fn; },
    skipWaiting() {},
    clients: { claim: async () => {} },
  },
  caches: {
    open: async () => ({ addAll: async () => {}, put: async () => {} }),
    keys: async () => [],
    match: async () => undefined,
    delete: async () => true,
  },
  fetch: async () => ({ ok: false, type: "basic", clone() { return this; } }),
  URL,
  console,
};
swSandbox.self.registration = {};
vm.runInNewContext(swJs, swSandbox, { filename: "sw.js" });
check("sw fetch handler registered", typeof swHandlers.fetch === "function");

let intercepted = [];
const mkEvent = (url) => ({
  request: { method: "GET", url },
  respondWith: () => { intercepted.push(url); },
});
for (const u of [
  "http://x/api/status",
  "http://x/api/status?token=abc",
  "http://x/v1/audio/transcriptions",
  "http://x/static/app.js?token=abc",
]) {
  intercepted = [];
  swHandlers.fetch(mkEvent(u));
  check(`sw never intercepts ${u.replace("http://x", "")}`, intercepted.length === 0);
}
intercepted = [];
swHandlers.fetch(mkEvent("http://x/static/style.css"));
check("sw still caches static shell", intercepted.length === 1);

// ------------------------------------------------------- style guards
const css = fs.readFileSync(path.join(ROOT, "app/server/static/style.css"), "utf8");
check("css has no gradient", !/gradient\(/.test(css));
check("css has no box-shadow glow", !/box-shadow/.test(css));
const emojiRe = /[\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}\u{2B00}-\u{2BFF}]/u;
check("html has no emoji", !emojiRe.test(html));
check("html uses inline SVG icons", (html.match(/<svg/g) || []).length >= 10);
check("no setInterval in app.js", !/\bsetInterval\s*\(/.test(appJs));
check("sw cache bumped to sona-v8", swJs.includes("sona-v8"));
check("html declares dark color-scheme meta", html.includes('name="color-scheme" content="dark"'));
check("css uses @starting-style and prefers-reduced-motion", css.includes("@starting-style") && css.includes("prefers-reduced-motion"));

// Brand & icon system verification
const manifest = JSON.parse(fs.readFileSync(path.join(ROOT, "app/server/static/manifest.webmanifest"), "utf8"));
check("html branded as 声映 Sona with inline brand mark", html.includes("<title>声映 Sona</title>") && html.includes('class="brand-mark"'));
check("manifest branded as 声映 Sona", manifest.name === "声映 Sona" && manifest.short_name === "声映");
const requiredIcons = [
  "assets/app_icon.ico",
  "app/server/static/icons/icon-512.png",
  "app/server/static/icons/icon-192.png",
  "app/server/static/icons/apple-touch-icon.png",
  "app/server/static/icons/favicon-32.png",
  "app/server/static/icons/favicon.ico",
];
check("all desktop & Web/PWA icon assets exist", requiredIcons.every((p) => fs.existsSync(path.join(ROOT, p))));

// ------------------------------------------------------- M3 features
// WS heartbeat ping/pong & reconnect button
check("btn-reconnect bound", typeof byId("btn-reconnect").onclick === "function");
ws.onopen();
const pingTimer = [...timers].reverse().find((t) => t.ms === 20000);
check("ws heartbeat timer scheduled", !!pingTimer);
if (pingTimer) pingTimer.fn();
check("ws heartbeat sends ping", ws.sent.some((s) => String(s).includes('"ping"')));
dispatch({ type: "pong" });

// Instant same-model switch skips 20s banner
let instantCalls = [];
fetchHandler = async (url, opts) => {
  instantCalls.push({ url, body: opts?.body });
  return {
    ok: true, status: 200,
    json: async () => ({
      ...statusMsg("BBB", { asr_mode: "mixed", mode_models: { ja: "haas", en: "cohere", mixed: "cohere" } }),
      ok: true, switching: false, instant: true,
    }),
    statusText: "OK",
  };
};
dispatch(statusMsg("BBB", {
  asr_mode: "en",
  modes: ["ja", "en", "mixed"],
  mode_models: { ja: "haas", en: "cohere", mixed: "cohere" },
}));
byId("banner").className = "banner hidden";
const mixedChip = byId("modes").children.find((c) => c.dataset.mode === "mixed");
mixedChip.onclick();
await new Promise((r) => setImmediate(r));
await new Promise((r) => setImmediate(r));
check(
  "instant same-model switch skips 20s banner and shows toast",
  byId("banner").classList.contains("hidden")
    && byId("toast").textContent.includes("已切换至")
    && instantCalls.some((c) => String(c.body).includes("mixed")),
);

// Quick-add term modal submits /api/preset/quick_add
let quickAddBody = null;
fetchHandler = async (url, opts) => {
  if (String(url).includes("/api/preset/quick_add")) quickAddBody = JSON.parse(opts.body);
  return { ok: true, status: 200, json: async () => ({ ok: true, lint: [] }), statusText: "OK" };
};
byId("term-source").value = "Cartethyia";
byId("term-target").value = "卡提希娅";
byId("term-alias").value = "Cartesia";
byId("term-ok").onclick();
await new Promise((r) => setImmediate(r));
await new Promise((r) => setImmediate(r));
check(
  "quick-add term modal posts /api/preset/quick_add",
  quickAddBody && quickAddBody.source === "Cartethyia" && quickAddBody.alias === "Cartesia",
  JSON.stringify(quickAddBody),
);

// Apple HIG: Zen / Cinema immersion mode & Escape dismissal
const btnZen = byId("btn-zen");
const btnZenExit = byId("btn-zen-exit");
btnZen.onclick();
check(
  "zen mode hides chrome and reveals floating exit pill",
  sandbox.document.body.classList.contains("zen-mode")
    && btnZen.classList.contains("on")
    && !btnZenExit.classList.contains("hidden"),
);
sandbox.document.dispatch("keydown", { key: "Escape" });
check(
  "Escape key exits zen mode",
  !sandbox.document.body.classList.contains("zen-mode")
    && btnZenExit.classList.contains("hidden"),
);
btnZen.onclick();
btnZenExit.onclick();
check(
  "floating exit pill exits zen mode",
  !sandbox.document.body.classList.contains("zen-mode")
    && !btnZen.classList.contains("on")
    && btnZenExit.classList.contains("hidden"),
);

// Term modal closes on Escape & backdrop click
byId("term-modal").classList.remove("hidden");
sandbox.document.dispatch("keydown", { key: "Escape" });
check("Escape key closes term modal", byId("term-modal").classList.contains("hidden"));
byId("term-modal").classList.remove("hidden");
byId("term-modal").onclick({ target: byId("term-modal") });
check("backdrop click closes term modal", byId("term-modal").classList.contains("hidden"));

// Apple Interaction Paradigm: line double-click copy, token chips + progressive disclosure
dispatch({ type: "subtitle", id: 88, source: "We fought Cartesia in Rinascita", lang: "en", asr_ms: 15 });
dispatch({ type: "translation", id: 88, translation: "我们在黎那汐塔迎战卡提", mt_ms: 25 });
const latestLine = subsEl.children[subsEl.children.length - 1];
check("subtitle line binds double-click copy", typeof latestLine.ondblclick === "function");
const actionsBar = latestLine.children[latestLine.children.length - 1];
const addTermBtn = actionsBar.children.find((b) => b.textContent === "+词条");
addTermBtn.onclick({ stopPropagation() {} });
const termChips = byId("term-chips").children.filter((c) => c.classList.contains("term-chip"));
const advBox = byId("term-adv");
const advClosedInitially = !advBox.open;
termChips[0].onclick({});
const firstFilledSrc = byId("term-source").value === termChips[0].textContent;
termChips[1].onclick({});
const secondFilledAliasAndOpenedAdv = byId("term-alias").value.includes(termChips[1].textContent) && advBox.open === true;
check(
  "web quick-term token chips fill source/alias & auto-disclose advanced box",
  termChips.length >= 2 && advClosedInitially && firstFilledSrc && secondFilledAliasAndOpenedAdv,
  `chips=${termChips.map((c) => c.textContent).join(",")}`,
);
byId("term-modal").classList.add("hidden");

// Forgiving Undo on clear
fetchHandler = async () => ({ ok: true, status: 200, json: async () => ({ ok: true }), statusText: "OK" });
const linesBeforeClear = subsEl.children.length;
await byId("btn-clear").onclick();
dispatch({ type: "clear" });
const undoBtn = byId("toast").children.find((c) => c.textContent === "撤销");
check("clear surfaces forgiving Undo toast action", linesBeforeClear > 0 && !!undoBtn);
if (undoBtn) undoBtn.onclick();
check("clicking Undo restores cleared subtitles", subsEl.children.length >= linesBeforeClear, `restored=${subsEl.children.length}`);

// Unified keyboard choreography (F zen, 2/1 tabs, ignored inside INPUT)
sandbox.document.dispatch("keydown", { key: "f", target: { tagName: "BODY" } });
const fToggledZen = sandbox.document.body.classList.contains("zen-mode");
sandbox.document.dispatch("keydown", { key: "f", target: { tagName: "INPUT" } });
const inputIgnored = sandbox.document.body.classList.contains("zen-mode");
sandbox.document.dispatch("keydown", { key: "f", target: { tagName: "BODY" } });
sandbox.document.dispatch("keydown", { key: "2", target: { tagName: "BODY" } });
const key2Desk = byId("tab-desk").classList.contains("active");
sandbox.document.dispatch("keydown", { key: "1", target: { tagName: "BODY" } });
const key1Subs = byId("tab-subs").classList.contains("active");
check(
  "keyboard shortcuts choreograph zen/tabs and respect focused inputs",
  fToggledZen && inputIgnored && !sandbox.document.body.classList.contains("zen-mode") && key2Desk && key1Subs,
);
check(
  "connection tab isolates diagnostics into #diag-status",
  byId("run-status").innerHTML.includes("听译语言") && byId("diag-status").innerHTML.includes("引擎状态"),
);

console.log(failures === 0 ? "\nWEB SMOKE: ALL PASS" : `\nWEB SMOKE: ${failures} FAILURES`);
process.exit(failures === 0 ? 0 : 1);