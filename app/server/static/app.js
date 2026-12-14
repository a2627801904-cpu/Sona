(() => {
  "use strict";

  const MAX_LINES = 40;
  const params = new URLSearchParams(location.search);
  const state = {
    token: params.get("token") || localStorage.getItem("livesub_token") || "",
    status: null,
    ws: null,
    backoff: 1000,
    lines: new Map(),
    switching: false,
    pendingMode: null,
    serverBase: localStorage.getItem("livesub_server") || "",
    wakeLock: null,
    sessionId: null,
    atBottom: true,
    zenMode: false,
    wsConnected: false,
    clearedSnapshot: null,
    displayMode: localStorage.getItem("livesub_display") || "bilingual",
    history: [],
  };

  // P1-4: persist the pairing token, then scrub it from the address bar so it
  // never lingers in browser history / screenshots / Referer.
  if (params.get("token")) {
    localStorage.setItem("livesub_token", state.token);
    params.delete("token");
    const qs = params.toString();
    window.history.replaceState(null, "", location.pathname + (qs ? "?" + qs : "") + location.hash);
  }

  const $ = (id) => document.getElementById(id);
  const el = {
    dot: $("conn-dot"), conn: $("conn-text"), btnReconnect: $("btn-reconnect"),
    banner: $("banner"),
    subs: $("subs"), latest: $("btn-latest"),
    modes: $("modes"), preset: $("preset"), displayMode: $("display-mode"),
    stats: $("stats"), pause: $("btn-pause"),
    icPause: $("ic-pause"), icPlay: $("ic-play"),
    srcText: $("src-text"), srcCount: $("src-count"),
    targetSeg: $("target-seg"), deskPreset: $("desk-preset"),
    deskOut: $("desk-out"), deskMeta: $("desk-meta"),
    translate: $("btn-translate"), copy: $("btn-copy"), srcClear: $("btn-src-clear"),
    file: $("audio-file"), mic: $("btn-mic"), micLabel: $("mic-label"), micHint: $("mic-hint"),
    audioOut: $("audio-out"), audioMeta: $("audio-meta"),
    historyList: $("history-list"),
    serverAddr: $("server-addr"), tokenInput: $("token-input"),
    connStatus: $("conn-status"), runStatus: $("run-status"), diagStatus: $("diag-status"),
    btnApplyServer: $("btn-apply-server"),
    wakeLockBtn: $("btn-wakelock"),
    btnZen: $("btn-zen"), btnZenExit: $("btn-zen-exit"),
    authModal: $("auth-modal"), authInput: $("auth-input"),
    authOk: $("auth-ok"), authCancel: $("auth-cancel"),
    termModal: $("term-modal"), termPresetLabel: $("term-preset-label"),
    termPreview: $("term-preview"), termChips: $("term-chips"),
    termAdv: $("term-adv"), termSource: $("term-source"),
    termTarget: $("term-target"), termAlias: $("term-alias"),
    termKeyword: $("term-keyword"), termLint: $("term-lint"),
    termCancel: $("term-cancel"), termOk: $("term-ok"),
    toast: $("toast"),
  };

  const TARGET_LANGS = ["中文", "English", "日本語"];
  const MODE_LABELS = {
    ja: "日语对话",
    en: "英语精听",
    ja_cohere: "日语精听",
    mixed: "多语混说",
  };
  const modeLabel = (key) => MODE_LABELS[key] || key || "-";
  let targetLang = localStorage.getItem("livesub_target") || "中文";

  // ------------------------------------------------------------- toast

  let toastTimer = null;
  function toast(text, msec, actionLabel, onAction) {
    el.toast.textContent = text;
    if (actionLabel && typeof onAction === "function") {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "toast-act";
      btn.textContent = actionLabel;
      btn.onclick = () => {
        if (toastTimer) clearTimeout(toastTimer);
        el.toast.classList.add("hidden");
        onAction();
      };
      el.toast.appendChild(btn);
    }
    el.toast.classList.remove("hidden");
    if (toastTimer) clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.toast.classList.add("hidden"), msec || 2400);
  }

  // ------------------------------------------------------------------ net

  function base() {
    return state.serverBase || location.origin;
  }

  function headers(extra) {
    const h = Object.assign({}, extra || {});
    if (state.token) h["Authorization"] = "Bearer " + state.token;
    return h;
  }

  // In-page auth modal (replaces blocking prompt). Single-flight: concurrent
  // 401s share one modal; each request retries at most once.
  let authPrompt = null;

  function showAuthModal() {
    return new Promise((resolve) => {
      el.authInput.value = "";
      el.authModal.classList.remove("hidden");
      try { el.authInput.focus(); } catch (_) {}
      const done = (ok) => {
        el.authModal.classList.add("hidden");
        el.authOk.onclick = null;
        el.authCancel.onclick = null;
        el.authInput.onkeydown = null;
        resolve(ok);
      };
      el.authOk.onclick = () => {
        const token = el.authInput.value.trim();
        if (!token) { done(false); return; }
        state.token = token;
        localStorage.setItem("livesub_token", token);
        if (el.tokenInput) el.tokenInput.value = token;
        done(true);
      };
      el.authCancel.onclick = () => done(false);
      el.authInput.onkeydown = (ev) => {
        if (ev.key === "Enter") el.authOk.onclick();
        if (ev.key === "Escape") done(false);
      };
    });
  }

  function askToken() {
    if (!authPrompt) {
      authPrompt = showAuthModal().finally(() => { authPrompt = null; });
    }
    return authPrompt;
  }

  async function api(path, options, retried) {
    const res = await fetch(base() + path, Object.assign({}, options, {
      headers: headers((options || {}).headers),
    }));
    if (res.status === 401 && !retried) {
      if (await askToken()) {
        return api(path, options, true);
      }
    }
    if (!res.ok) {
      let detail = res.statusText;
      try { detail = (await res.json()).detail || detail; } catch (_) {}
      throw new Error(detail);
    }
    return res.json();
  }

  function wsUrl() {
    const root = state.serverBase
      ? state.serverBase.replace(/^http/, "ws")
      : `${location.protocol === "https:" ? "wss:" : "ws:"}//${location.host}`;
    const q = state.token ? "?token=" + encodeURIComponent(state.token) : "";
    return `${root}/ws/subtitles${q}`;
  }

  function escHtml(s) {
    return String(s == null ? "" : s)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  let pingTimer = null;
  let pongTimer = null;
  let reconnectTimer = null;

  function clearHeartbeat() {
    if (pingTimer) { clearTimeout(pingTimer); pingTimer = null; }
    if (pongTimer) { clearTimeout(pongTimer); pongTimer = null; }
  }

  function scheduleHeartbeat(ws) {
    clearHeartbeat();
    pingTimer = setTimeout(() => {
      if (state.ws !== ws || ws.readyState === 3) return;
      try { ws.send(JSON.stringify({ type: "ping" })); } catch (_) {}
      pongTimer = setTimeout(() => {
        if (state.ws === ws) {
          try { ws.close(); } catch (_) {}
        }
      }, 5000);
    }, 20000);
  }

  function connect() {
    if (reconnectTimer) { clearTimeout(reconnectTimer); reconnectTimer = null; }
    clearHeartbeat();
    const ws = new WebSocket(wsUrl());
    state.ws = ws;

    ws.onopen = () => {
      state.backoff = 1000;
      state.wsConnected = true;
      el.dot.className = state.switching ? "dot warn" : "dot ok";
      el.conn.textContent = state.switching ? "切换中" : "已连接";
      el.btnReconnect.classList.add("hidden");
      scheduleHeartbeat(ws);
    };
    ws.onmessage = (ev) => {
      let msg;
      try { msg = JSON.parse(ev.data); } catch (_) { return; }
      if (msg.type === "pong") {
        if (pongTimer) { clearTimeout(pongTimer); pongTimer = null; }
        scheduleHeartbeat(ws);
        return;
      }
      handleEvent(msg);
    };
    ws.onclose = () => {
      clearHeartbeat();
      if (state.ws !== ws) return;
      state.wsConnected = false;
      el.dot.className = "dot err";
      el.conn.textContent = "重连中";
      el.btnReconnect.classList.remove("hidden");
      reconnectTimer = setTimeout(connect, state.backoff);
      state.backoff = Math.min(state.backoff * 2, 8000);
    };
    ws.onerror = () => ws.close();
  }

  el.btnReconnect.onclick = () => {
    state.backoff = 1000;
    if (state.ws) { try { state.ws.close(); } catch (_) {} }
    connect();
  };

  // --------------------------------------------------------------- events

  function handleEvent(msg) {
    switch (msg.type) {
      case "status": renderStatus(msg); break;
      case "subtitle": addLine(msg); break;
      case "translation": fillTranslation(msg); break;
      case "subtitle_partial": upsertPartial(msg); break;
      case "translation_partial": fillPartialTranslation(msg); break;
      case "clear": clearLines(); break;
      default: break;
    }
  }

  // -------------------------------------------- streaming draft (incremental)

  function upsertPartial(msg) {
    let node = state.lines.get(msg.id);
    if (!node) {
      // draft arrived before any final: create the row in place
      addLine({ id: msg.id, source: "", lang: msg.lang || "", asr_ms: 0 });
      node = state.lines.get(msg.id);
      if (!node) return;
      node._rev = 0;
    }
    if ((node._rev || 0) >= msg.rev) return; // stale draft
    node._rev = msg.rev;
    const src = node.querySelector(".src");
    const tag = src.querySelector(".tag");
    src.textContent = msg.text;
    if (tag) src.appendChild(tag);
    node.classList.add("is-draft");
    if (state.atBottom) scrollToLatest();
  }

  function fillPartialTranslation(msg) {
    const node = state.lines.get(msg.id);
    if (!node) return;
    if ((node._dstRev || 0) >= msg.rev) return;
    node._dstRev = msg.rev;
    const dst = node.querySelector(".dst");
    dst.textContent = msg.translation;
    dst.classList.add("pending");
    if (state.atBottom) scrollToLatest();
  }

  // ------------------------------------------------------ subtitle stream

  async function copyText(text) {
    if (!text) return;
    try {
      await navigator.clipboard.writeText(text);
      toast("已复制");
    } catch (_) {
      const ta = document.createElement("textarea");
      ta.value = text;
      document.body.appendChild(ta);
      ta.select();
      try { document.execCommand("copy"); toast("已复制"); }
      catch (e) { toast("复制失败"); }
      ta.remove();
    }
  }

  function lineCopyPayload(node) {
    const src = node.querySelector(".src");
    const dst = node.querySelector(".dst");
    const srcText = (node._rawSource || (src ? src.textContent : "")).trim();
    const dstText = (dst ? dst.textContent : "").trim();
    return dstText && dstText !== "…" ? `${srcText}\n${dstText}` : srcText;
  }

  function copyLatestLine() {
    let last = null;
    state.lines.forEach((n) => { last = n; });
    if (!last) {
      toast("当前没有可复制的字幕", 1400);
      return;
    }
    copyText(lineCopyPayload(last));
  }

  function buildLineActions(node) {
    const bar = document.createElement("div");
    bar.className = "line-actions";

    const mkBtn = (label, cls, handler) => {
      const b = document.createElement("button");
      b.type = "button";
      b.className = "line-act-btn" + (cls ? " " + cls : "");
      b.textContent = label;
      b.onclick = (ev) => {
        if (ev && ev.stopPropagation) ev.stopPropagation();
        handler();
      };
      return b;
    };

    bar.appendChild(mkBtn("复制", "", () => {
      copyText(lineCopyPayload(node));
    }));

    bar.appendChild(mkBtn("去翻译", "", () => {
      const srcText = (node._rawSource || "").trim();
      if (!srcText) return;
      el.srcText.value = srcText;
      updateCount();
      const deskTab = document.querySelectorAll(".tab")[1];
      if (deskTab && deskTab.onclick) deskTab.onclick();
    }));

    bar.appendChild(mkBtn("+词条", "accent", () => {
      const dst = node.querySelector(".dst");
      const dstText = (dst ? dst.textContent : "").trim();
      openTermModal(node._rawSource || "", dstText === "…" ? "" : dstText);
    }));

    return bar;
  }

  function applyDisplayMode() {
    const hideSrc = state.displayMode === "translation";
    const hideDst = state.displayMode === "source";
    state.lines.forEach((node) => {
      node.classList.toggle("hide-src", hideSrc);
      node.classList.toggle("hide-dst", hideDst);
    });
  }

  function addLine(msg) {
    const empty = el.subs.querySelector(".empty");
    if (empty) empty.remove();

    // final for an id that already has a draft row: lock it in place
    let node = state.lines.get(msg.id);
    if (node) {
      node._rawSource = msg.source || "";
      const src = node.querySelector(".src");
      const tag0 = src.querySelector(".tag");
      src.textContent = msg.source;
      const tag = tag0 || document.createElement("span");
      tag.className = "tag";
      tag.textContent = `${msg.lang || ""} ${msg.asr_ms || 0}ms`;
      src.appendChild(tag);
      node.classList.remove("is-draft");
      node._rev = 1e9; // finals win over any late draft
      if (state.atBottom) scrollToLatest();
      return;
    }

    node = document.createElement("div");
    node.className = "line";
    node._rawSource = msg.source || "";
    node._lang = msg.lang || "";
    node._asrMs = msg.asr_ms || 0;
    node.innerHTML = '<div class="src"></div><div class="dst pending">…</div>';
    node.querySelector(".src").textContent = msg.source;
    const tag = document.createElement("span");
    tag.className = "tag";
    tag.textContent = `${msg.lang || ""} ${msg.asr_ms || 0}ms`;
    node.querySelector(".src").appendChild(tag);
    node.appendChild(buildLineActions(node));
    node.onclick = () => {
      const wasOpen = node.classList.contains("actions-open");
      state.lines.forEach((n) => n.classList.remove("actions-open"));
      if (!wasOpen) node.classList.add("actions-open");
    };
    node.ondblclick = (ev) => {
      if (ev && ev.stopPropagation) ev.stopPropagation();
      node.classList.remove("actions-open");
      copyText(lineCopyPayload(node));
    };
    if (state.displayMode === "translation") node.classList.add("hide-src");
    if (state.displayMode === "source") node.classList.add("hide-dst");
    el.subs.appendChild(node);
    state.lines.set(msg.id, node);

    while (state.lines.size > MAX_LINES) {
      const oldest = state.lines.keys().next().value;
      const old = state.lines.get(oldest);
      if (old) old.remove();
      state.lines.delete(oldest);
    }

    if (state.atBottom) {
      scrollToLatest();
    } else {
      // user is reading history: never yank them down, offer the pill instead
      el.latest.classList.remove("hidden");
      el.latest.classList.add("fresh");
    }
  }

  function fillTranslation(msg) {
    const node = state.lines.get(msg.id);
    if (!node) return;
    const dst = node.querySelector(".dst");
    dst.textContent = msg.translation;
    dst.classList.remove("pending");
    dst.classList.add("arrived");
    node._dstRev = 1e9;
    if (state.atBottom) scrollToLatest();
  }

  function clearLines() {
    state.lines.clear();
    el.subs.innerHTML = '<div class="empty"><span class="pulse"></span>聆听中，静候声起</div>';
    el.latest.classList.add("hidden");
    state.atBottom = true;
  }

  function scrollToLatest() {
    el.subs.scrollTop = el.subs.scrollHeight;
  }

  el.subs.addEventListener("scroll", () => {
    const gap = el.subs.scrollHeight - el.subs.scrollTop - el.subs.clientHeight;
    state.atBottom = gap < 48;
    if (state.atBottom) {
      el.latest.classList.add("hidden");
      el.latest.classList.remove("fresh");
    } else if (state.lines.size > 0) {
      el.latest.classList.remove("hidden");
    }
  });

  el.subs.onclick = (ev) => {
    if (ev && ev.target === el.subs) {
      state.lines.forEach((n) => n.classList.remove("actions-open"));
    }
  };

  el.latest.onclick = () => {
    state.atBottom = true;
    scrollToLatest();
    el.latest.classList.add("hidden");
    el.latest.classList.remove("fresh");
  };

  // -------------------------------------------------------------- status

  function renderStatus(s) {
    // P1-12: a new gateway session restarts utterance ids from 1 — drop the
    // old subtitle map/DOM so translations can never backfill the wrong line.
    if (s.session_id && state.sessionId && s.session_id !== state.sessionId) {
      clearLines();
    }
    if (s.session_id) state.sessionId = s.session_id;
    state.status = s;
    const switching = s.asr_state === "switching";
    state.switching = switching;
    if (!switching) state.pendingMode = null;

    if (switching) {
      showBanner("正在切换听译语言，请稍候…", false);
      if (state.wsConnected) {
        el.dot.className = "dot warn";
        el.conn.textContent = "切换中";
      }
    } else if (s.asr_state === "error") {
      showBanner("听译引擎遇到异常：" + (s.asr_error || "请稍后重试") + " · 点击当前语言可重试", true);
      if (state.wsConnected) {
        el.dot.className = "dot err";
        el.conn.textContent = "引擎异常";
      }
    } else if (s.device_warning) {
      showBanner(s.device_warning, false);
      if (state.wsConnected) {
        el.dot.className = "dot ok";
        el.conn.textContent = "已连接";
      }
    } else {
      hideBanner();
      if (state.wsConnected) {
        el.dot.className = "dot ok";
        el.conn.textContent = "已连接";
      }
    }

    renderModes(s);
    fillPresets(el.preset, s.presets, s.pipeline ? s.pipeline.preset : "");
    fillPresets(el.deskPreset, s.presets, "", "跟随当前场景");

    const p = s.pipeline || {};
    const paused = !!p.paused;
    el.icPause.classList.toggle("hidden", paused);
    el.icPlay.classList.toggle("hidden", !paused);
    el.pause.title = paused ? "继续识别" : "暂停识别";
    el.pause.classList.toggle("on", paused);

    const lat = p.latency || {};
    const last = lat.last;
    const stateText = s.asr_state === "ready" ? (paused ? "已暂停" : "聆听中")
      : s.asr_state === "switching" ? "切换中"
      : s.asr_state === "error" ? "异常" : "准备中";
    if (last) {
      el.stats.textContent =
        `${modeLabel(s.asr_mode)} · ${stateText} · 听写 ${Math.round(last.asr_ms || 0)}ms · ` +
        `翻译 ${Math.round(last.mt_ms || 0)}ms`;
    } else {
      el.stats.textContent =
        `${modeLabel(s.asr_mode)} · ${stateText} · ` +
        `翻译引擎${s.mt_ready ? "已就绪" : "准备中"}`;
    }
    renderConnStatus();
  }

  function renderModes(s) {
    el.modes.innerHTML = "";
    const switching = s.asr_state === "switching";
    const errored = s.asr_state === "error";
    (s.modes || []).forEach((mode) => {
      const b = document.createElement("button");
      b.type = "button";
      const active = mode === s.asr_mode;
      b.dataset.mode = mode;
      b.className = "chip" + (active ? " active" : "") +
        (switching && mode === state.pendingMode ? " busy" : "");
      b.textContent = modeLabel(mode);
      b.disabled = switching;
      b.onclick = () => switchMode(mode);
      if (errored && active) b.title = "点击重试当前语言";
      el.modes.appendChild(b);
    });
  }

  function fillPresets(select, presets, current, placeholder) {
    const keep = select.value;
    select.innerHTML = "";
    if (placeholder) {
      const opt = document.createElement("option");
      opt.value = "";
      opt.textContent = placeholder;
      select.appendChild(opt);
    }
    (presets || []).forEach((p) => {
      const opt = document.createElement("option");
      opt.value = p.name;
      opt.textContent = `${p.label || p.name}（${p.terms}）`;
      select.appendChild(opt);
    });
    select.value = current || keep || "";
  }

  function showBanner(text, isError) {
    el.banner.textContent = text;
    el.banner.className = "banner" + (isError ? " err" : "");
  }

  function hideBanner() { el.banner.className = "banner hidden"; }

  // ------------------------------------------------------------- actions

  async function switchMode(mode) {
    if (state.switching) return;
    const s = state.status || {};
    // error state: clicking the current mode retries it (P1-2 parity)
    if (mode === s.asr_mode && s.asr_state !== "error") return;
    const models = s.mode_models || {};
    const isInstant = s.asr_state === "ready" && models[mode] && models[mode] === models[s.asr_mode];
    if (!isInstant) {
      state.switching = true;
      state.pendingMode = mode;
      if (state.status) renderModes(state.status);
      Array.from(el.modes.children).forEach((b) => (b.disabled = true));
      showBanner("正在切换听译语言，请稍候…", false);
    }
    try {
      const res = await api("/api/asr/mode", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ mode }),
      });
      if (res && res.instant) {
        renderStatus(res);
        toast(`已切换至 ${modeLabel(mode)}`);
      }
    } catch (err) {
      toast("切换失败：" + err.message);
      showBanner("切换失败：" + err.message, true);
      state.switching = false;
      state.pendingMode = null;
      refreshStatus();
    }
  }

  async function refreshStatus() {
    try {
      renderStatus(await api("/api/status"));
    } catch (_) { /* the socket will retry */ }
  }

  el.pause.onclick = async () => {
    const p = (state.status || {}).pipeline || {};
    try {
      await api("/api/control", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ paused: !p.paused }),
      });
    } catch (err) { toast("操作失败：" + err.message); }
  };

  function snapshotLines() {
    const snap = [];
    state.lines.forEach((node, id) => {
      const dst = node.querySelector(".dst");
      const dstText = (dst ? dst.textContent : "").trim();
      snap.push({
        id,
        source: node._rawSource || "",
        translation: dstText === "…" ? "" : dstText,
        lang: node._lang || "",
        asr_ms: node._asrMs || 0,
      });
    });
    return snap;
  }

  function restoreClearedLines() {
    const snap = state.clearedSnapshot;
    if (!snap || !snap.length) return;
    state.clearedSnapshot = null;
    snap.forEach((item) => {
      addLine({ id: item.id, source: item.source, lang: item.lang, asr_ms: item.asr_ms });
      if (item.translation) {
        fillTranslation({ id: item.id, translation: item.translation });
      }
    });
    toast("已恢复字幕", 1600);
  }

  $("btn-clear").onclick = async () => {
    const snap = snapshotLines();
    try {
      await api("/api/control", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ clear: true }),
      });
      if (snap.length) {
        state.clearedSnapshot = snap;
        toast("已清空字幕", 5000, "撤销", restoreClearedLines);
      }
    } catch (err) { toast("清空失败：" + err.message); }
  };

  $("btn-font-up").onclick = () => bumpFont(2, true);
  $("btn-font-down").onclick = () => bumpFont(-2, true);

  function bumpFont(delta, announce) {
    const root = document.documentElement;
    const cur = parseInt(getComputedStyle(root).getPropertyValue("--sub-size"), 10) || 20;
    const next = Math.max(13, Math.min(40, cur + delta));
    root.style.setProperty("--sub-size", next + "px");
    localStorage.setItem("livesub_font", String(next));
    if (announce) toast(`字号 ${next}px`, 900);
  }

  el.preset.onchange = async () => {
    try {
      await api("/api/preset", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ preset: el.preset.value }),
      });
    } catch (err) { toast("切换场景失败：" + err.message); }
  };

  el.displayMode.value = state.displayMode;
  el.displayMode.onchange = () => {
    state.displayMode = el.displayMode.value;
    localStorage.setItem("livesub_display", state.displayMode);
    applyDisplayMode();
  };  // ---------------------------------------------------------------- desk

  function renderTargetSeg() {
    Array.from(el.targetSeg.children).forEach((b) => {
      b.classList.toggle("active", b.dataset.lang === targetLang);
    });
  }
  Array.from(el.targetSeg.children).forEach((b) => {
    b.onclick = () => {
      targetLang = b.dataset.lang;
      localStorage.setItem("livesub_target", targetLang);
      renderTargetSeg();
    };
  });
  renderTargetSeg();

  function updateCount() {
    el.srcCount.textContent = String(el.srcText.value.length);
    if (el.srcText.style && el.srcText.scrollHeight > 92) {
      el.srcText.style.height = "auto";
      el.srcText.style.height = Math.min(260, el.srcText.scrollHeight) + "px";
    }
  }
  el.srcText.addEventListener("input", updateCount);
  el.srcClear.onclick = () => { el.srcText.value = ""; updateCount(); el.srcText.focus(); };

  async function doTranslate() {
    const text = el.srcText.value.trim();
    if (!text) return;
    el.translate.disabled = true;
    el.deskOut.textContent = "翻译中…";
    el.deskMeta.textContent = "";
    try {
      const res = await api("/api/translate", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          text,
          target_lang: targetLang,
          preset: el.deskPreset.value || null,
        }),
      });
      el.deskOut.textContent = res.translation || "（空）";
      el.deskMeta.textContent =
        `${res.latency_ms} ms · 命中词条 ${res.glossary_terms || 0}` +
        (res.note ? " · " + res.note : "");
      pushHistory(text, res.translation || "");
    } catch (err) {
      el.deskOut.textContent = "";
      toast("翻译失败：" + err.message);
    } finally {
      el.translate.disabled = false;
    }
  }

  el.translate.onclick = doTranslate;
  el.srcText.addEventListener("keydown", (ev) => {
    if ((ev.ctrlKey || ev.metaKey) && ev.key === "Enter") {
      ev.preventDefault();
      doTranslate();
    }
  });

  let copyFlashTimer = null;
  el.copy.onclick = async () => {
    const txt = (el.deskOut.textContent || "").trim();
    if (!txt) return;
    await copyText(txt);
    el.copy.textContent = "已复制 ✓";
    el.copy.classList.add("copied");
    if (copyFlashTimer) clearTimeout(copyFlashTimer);
    copyFlashTimer = setTimeout(() => {
      el.copy.textContent = "复制";
      el.copy.classList.remove("copied");
    }, 1200);
  };

  // ------------------------------------------------------- quick-add term

  const TERM_STOP = new Set([
    "the", "and", "for", "are", "but", "not", "you", "all", "can", "had", "her",
    "was", "one", "our", "out", "has", "his", "how", "its", "may", "new", "now",
    "see", "two", "way", "who", "did", "get", "let", "put", "say", "she", "too",
    "use", "is", "to", "in", "of", "on", "at", "we", "it", "he", "be", "or",
    "an", "as", "by", "do", "go", "if", "my", "no", "so", "up", "us", "this",
    "that", "with", "have", "from", "they", "will", "what", "when", "need",
  ]);

  function extractTermTokens(text) {
    const re = /[A-Za-z][A-Za-z0-9'-]{1,}|[\u30A0-\u30FFー]{2,}|[\u4E00-\u9FFF]{2,}/g;
    const seen = new Set();
    const out = [];
    const matches = String(text || "").match(re) || [];
    for (const raw of matches) {
      const tok = raw.replace(/^[-']+|[-']+$/g, "");
      if (tok.length < 2) continue;
      const low = tok.toLowerCase();
      if (TERM_STOP.has(low) || seen.has(low)) continue;
      seen.add(low);
      out.push(tok);
      if (out.length >= 8) break;
    }
    return out;
  }

  function pickTermToken(word, toAlias) {
    const existing = el.termSource.value.trim();
    const wantAlias = toAlias || (!!existing && existing.toLowerCase() !== word.toLowerCase());
    if (wantAlias) {
      const cur = el.termAlias.value.split(/[,，]/).map((s) => s.trim()).filter(Boolean);
      if (!cur.some((a) => a.toLowerCase() === word.toLowerCase())) cur.push(word);
      el.termAlias.value = cur.join(", ");
      el.termAdv.open = true;
    } else {
      el.termSource.value = word;
      try { el.termTarget.focus(); } catch (_) {}
    }
  }

  function openTermModal(sourceText, targetText) {
    const s = state.status || {};
    const presetName = (s.pipeline && s.pipeline.preset) || el.preset.value || "";
    const presetObj = (s.presets || []).find((p) => p.name === presetName);
    el.termPresetLabel.textContent = presetObj ? (presetObj.label || presetName) : (presetName || "默认");
    if (sourceText || targetText) {
      el.termPreview.textContent =
        (sourceText ? `原文：${sourceText}` : "") +
        (sourceText && targetText ? "\n" : "") +
        (targetText ? `译文：${targetText}` : "");
      el.termPreview.classList.remove("hidden");
    } else {
      el.termPreview.classList.add("hidden");
    }
    el.termChips.innerHTML = "";
    const tokens = extractTermTokens(sourceText);
    if (tokens.length) {
      const hint = document.createElement("div");
      hint.className = "term-chips-hint";
      hint.textContent = "轻点词块直填词条 · 再点或 Shift+点击记为常见误识词";
      el.termChips.appendChild(hint);
      tokens.forEach((tok) => {
        const chip = document.createElement("button");
        chip.type = "button";
        chip.className = "term-chip";
        chip.textContent = tok;
        chip.onclick = (ev) => pickTermToken(tok, !!(ev && ev.shiftKey));
        el.termChips.appendChild(chip);
      });
      el.termChips.classList.remove("hidden");
    } else {
      el.termChips.classList.add("hidden");
    }
    el.termSource.value = "";
    el.termTarget.value = "";
    el.termAlias.value = "";
    el.termKeyword.value = "";
    el.termAdv.open = false;
    el.termLint.classList.add("hidden");
    el.termModal.classList.remove("hidden");
    try { el.termSource.focus(); } catch (_) {}
  }

  el.termCancel.onclick = () => el.termModal.classList.add("hidden");
  el.termModal.onclick = (ev) => {
    if (ev && ev.target === el.termModal) el.termModal.classList.add("hidden");
  };
  el.termOk.onclick = async () => {
    const source = el.termSource.value.trim();
    const target = el.termTarget.value.trim();
    if (!source || !target) {
      toast("请填写标准词条与期望译法");
      return;
    }
    const s = state.status || {};
    const preset = (s.pipeline && s.pipeline.preset) || el.preset.value || null;
    el.termOk.disabled = true;
    try {
      const res = await api("/api/preset/quick_add", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          preset,
          source,
          target,
          alias: el.termAlias.value.trim() || null,
          asr_keyword: el.termKeyword.value.trim() || null,
        }),
      });
      el.termModal.classList.add("hidden");
      if (res && res.lint && res.lint.length) {
        toast(`词条已保存（含 ${res.lint.length} 条提醒）`);
      } else {
        toast("词条已保存并立即生效");
      }
    } catch (err) {
      el.termLint.textContent = "保存失败：" + err.message;
      el.termLint.classList.remove("hidden");
    } finally {
      el.termOk.disabled = false;
    }
  };

  function pushHistory(src, dst) {
    state.history.unshift({ src, dst });
    if (state.history.length > 20) state.history.pop();
    el.historyList.innerHTML = "";
    state.history.forEach((h) => {
      const item = document.createElement("button");
      item.type = "button";
      item.className = "history-item";
      item.textContent = `${h.src} → ${h.dst}`;
      item.title = "点击回填";
      item.onclick = () => {
        el.srcText.value = h.src;
        updateCount();
        el.deskOut.textContent = h.dst;
        el.deskMeta.textContent = "";
      };
      el.historyList.appendChild(item);
    });
  }

  async function uploadAudio(blob, filename) {
    el.audioOut.textContent = "识别中…";
    el.audioMeta.textContent = "";
    const form = new FormData();
    form.append("file", blob, filename);
    form.append("translate_to", targetLang);
    try {
      const res = await api("/v1/audio/transcriptions", { method: "POST", body: form });
      el.audioOut.textContent =
        (res.text || "（未识别到语音）") + (res.translation ? "\n" + res.translation : "");
      el.audioMeta.textContent =
        `听写 ${res.asr_ms} ms` + (res.mt_ms ? ` · 翻译 ${res.mt_ms} ms` : "") +
        (res.filtered ? ` · 已过滤：${res.filtered}` : "");
      if (res.text) pushHistory(res.text, res.translation || "");
    } catch (err) {
      el.audioOut.textContent = "";
      toast("识别失败：" + err.message);
    }
  }

  el.file.onchange = async () => {
    const f = el.file.files[0];
    if (f) await uploadAudio(f, f.name);
    el.file.value = "";
  };

  let recorder = null;
  let chunks = [];

  async function blobToWav(blob) {
    const buf = await blob.arrayBuffer();
    const ac = new (window.AudioContext || window.webkitAudioContext)();
    const audio = await ac.decodeAudioData(buf);
    const data = audio.getChannelData(0);
    const rate = 16000;
    const ratio = audio.sampleRate / rate;
    const n = Math.floor(data.length / ratio);
    const pcm = new Int16Array(n);
    for (let i = 0; i < n; i++) {
      const start = Math.floor(i * ratio);
      const end = Math.max(start + 1, Math.floor((i + 1) * ratio));
      let sum = 0;
      for (let j = start; j < end; j++) sum += data[j];
      const v = Math.max(-1, Math.min(1, sum / (end - start)));
      pcm[i] = v * 32767;
    }
    await ac.close();

    const header = new DataView(new ArrayBuffer(44));
    const write = (off, str) => {
      for (let i = 0; i < str.length; i++) header.setUint8(off + i, str.charCodeAt(i));
    };
    write(0, "RIFF");
    header.setUint32(4, 36 + pcm.byteLength, true);
    write(8, "WAVEfmt ");
    header.setUint32(16, 16, true);
    header.setUint16(20, 1, true);
    header.setUint16(22, 1, true);
    header.setUint32(24, rate, true);
    header.setUint32(28, rate * 2, true);
    header.setUint16(32, 2, true);
    header.setUint16(34, 16, true);
    write(36, "data");
    header.setUint32(40, pcm.byteLength, true);
    return new Blob([header, pcm], { type: "audio/wav" });
  }

  if (!window.isSecureContext || !navigator.mediaDevices) {
    el.mic.disabled = true;
    el.micHint.textContent = "当前非加密连接，暂不支持直接录音，可使用「导入音频」";
  } else {
    el.mic.onclick = async () => {
      if (recorder && recorder.state === "recording") {
        recorder.stop();
        return;
      }
      try {
        const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
        chunks = [];
        recorder = new MediaRecorder(stream);
        recorder.ondataavailable = (e) => { if (e.data.size) chunks.push(e.data); };
        recorder.onstop = async () => {
          stream.getTracks().forEach((t) => t.stop());
          el.micLabel.textContent = "录音";
          el.mic.classList.remove("recording");
          try {
            const wav = await blobToWav(new Blob(chunks, { type: recorder.mimeType }));
            await uploadAudio(wav, "mic.wav");
          } catch (err) {
            toast("录音处理失败：" + err.message);
          }
        };
        recorder.start();
        el.micLabel.textContent = "停止";
        el.mic.classList.add("recording");
      } catch (err) {
        toast("无法访问麦克风：" + err.message);
      }
    };
  }

  // ------------------------------------------------------- connection tab

  function renderConnStatus() {
    if (!state.status) {
      el.connStatus.textContent = "正在等待主机响应…";
      el.runStatus.textContent = "";
      el.diagStatus.textContent = "";
      return;
    }
    const s = state.status;
    const p = s.pipeline || {};
    const lat = p.latency || {};
    el.connStatus.innerHTML =
      `当前主机：<b>${escHtml(base())}</b><br>` +
      `局域网地址：<b>${escHtml(s.base_url || "-")}</b> · 访问口令：${s.auth_required ? "已开启" : "未开启"}`;
    const asrReadyText = s.asr_state === "ready" ? "已就绪"
      : s.asr_state === "switching" ? "切换中"
      : s.asr_state === "error" ? "异常" : "准备中";
    el.runStatus.innerHTML =
      `听译语言：<b>${escHtml(modeLabel(s.asr_mode))}（${asrReadyText}）</b><br>` +
      `翻译引擎：<b>${s.mt_ready ? "已就绪" : "准备中"}</b>` +
      (s.device_warning ? `<br><span class="hint">${escHtml(s.device_warning)}</span>` : "");
    const latLine = lat.samples
      ? `<br>端到端延迟：P50 <b>${Math.round(lat.p50_e2e_ms || 0)}ms</b> · P95 <b>${Math.round(lat.p95_e2e_ms || 0)}ms</b>（${lat.samples} 句）`
      : "";
    el.diagStatus.innerHTML =
      `引擎状态：${escHtml(s.asr_state)} / ${escHtml(s.asr_mode)} · 计算设备：${escHtml(s.device_used || "-")}` +
      `<br>队列 ${p.asr_queue || 0} · 丢弃 ${p.asr_dropped || 0} · 分段 ${p.vad_segments || 0} · 强切 ${p.vad_forced_cuts || 0} · 自愈重启 ${s.asr_restarts || 0}/${s.mt_restarts || 0}` +
      latLine;
  }

  el.serverAddr.value = state.serverBase.replace(/^https?:\/\//, "");
  el.tokenInput.value = state.token;

  el.btnApplyServer.onclick = () => {
    const raw = el.serverAddr.value.trim().replace(/^https?:\/\//, "").replace(/\/+$/, "");
    if (raw && !/^\d{1,3}(\.\d{1,3}){3}:\d+$/.test(raw) && !/^[\w.-]+(:\d+)?$/.test(raw)) {
      toast("地址格式不正确，应为 IP:端口 或 域名:端口");
      return;
    }
    state.serverBase = raw ? `http://${raw}` : "";
    localStorage.setItem("livesub_server", state.serverBase);
    const token = el.tokenInput.value.trim();
    if (token !== state.token) {
      state.token = token;
      localStorage.setItem("livesub_token", token);
    }
    if (state.ws) { try { state.ws.close(); } catch (_) {} }
    state.backoff = 1000;
    state.sessionId = null;
    refreshStatus();
    connect();
    renderConnStatus();
    toast("已保存，正在连接");
  };

  async function setWakeLock(on) {
    if (!("wakeLock" in navigator)) {
      toast("当前浏览器不支持屏幕常亮");
      return;
    }
    if (on) {
      try {
        state.wakeLock = await navigator.wakeLock.request("screen");
        state.wakeLock.addEventListener("release", () => {
          el.wakeLockBtn.classList.remove("on");
        });
        el.wakeLockBtn.classList.add("on");
        toast("屏幕常亮已开启");
      } catch (err) {
        toast("常亮开启失败：" + err.message);
      }
    } else if (state.wakeLock) {
      await state.wakeLock.release();
      state.wakeLock = null;
      el.wakeLockBtn.classList.remove("on");
    }
  }

  el.wakeLockBtn.onclick = () => setWakeLock(!state.wakeLock);

  function setZenMode(on) {
    state.zenMode = !!on;
    document.body.classList.toggle("zen-mode", state.zenMode);
    el.btnZen.classList.toggle("on", state.zenMode);
    el.btnZenExit.classList.toggle("hidden", !state.zenMode);
    if (state.atBottom) scrollToLatest();
  }
  el.btnZen.onclick = () => setZenMode(!state.zenMode);
  el.btnZenExit.onclick = () => setZenMode(false);

  document.addEventListener("keydown", (ev) => {
    if (!ev) return;
    if (ev.key === "Escape") {
      if (!el.termModal.classList.contains("hidden")) {
        el.termModal.classList.add("hidden");
      } else if (state.zenMode) {
        setZenMode(false);
      }
      return;
    }
    if (ev.ctrlKey || ev.metaKey || ev.altKey) return;
    if (!el.authModal.classList.contains("hidden") || !el.termModal.classList.contains("hidden")) return;
    const tag = ev.target && ev.target.tagName ? String(ev.target.tagName).toUpperCase() : "";
    if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;

    if (ev.key === " " || ev.code === "Space") {
      if (ev.preventDefault) ev.preventDefault();
      if (el.pause.onclick) el.pause.onclick();
    } else if (ev.key === "f" || ev.key === "F") {
      setZenMode(!state.zenMode);
    } else if (ev.key === "+" || ev.key === "=") {
      bumpFont(2, true);
    } else if (ev.key === "-" || ev.key === "_") {
      bumpFont(-2, true);
    } else if (ev.key === "c" || ev.key === "C") {
      copyLatestLine();
    } else if (ev.key === "1" || ev.key === "2" || ev.key === "3") {
      const idx = Number(ev.key) - 1;
      const tab = document.querySelectorAll(".tab")[idx];
      if (tab && tab.onclick) tab.onclick();
    }
  });
  // PWA 从后台回到前台时重新申请常亮
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible" && state.wakeLock === null && el.wakeLockBtn.classList.contains("on")) {
      setWakeLock(true);
    }
  });

  // ---------------------------------------------------------------- init

  document.querySelectorAll(".tab").forEach((tab) => {
    tab.onclick = () => {
      document.querySelectorAll(".tab").forEach((t) => t.classList.remove("active"));
      document.querySelectorAll(".panel").forEach((p) => p.classList.remove("active"));
      tab.classList.add("active");
      $("tab-" + tab.dataset.tab).classList.add("active");
      if (tab.dataset.tab === "subs" && state.atBottom) scrollToLatest();
    };
  });

  const savedFont = localStorage.getItem("livesub_font");
  if (savedFont) document.documentElement.style.setProperty("--sub-size", savedFont + "px");

  const mql = window.matchMedia("(display-mode: standalone)");
  if (mql.matches) document.documentElement.classList.add("pwa");

  clearLines();
  updateCount();
  refreshStatus();
  connect();
  renderConnStatus();
})();