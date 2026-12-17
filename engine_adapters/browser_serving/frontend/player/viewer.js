(() => {
  const MODE_OPTIONS = {
    three_js: [
      { value: "dev_server", label: "Vite Dev Server (dev_server)" },
      { value: "preview", label: "Static Build Preview (preview)" },
    ],
    godot: [{ value: "web", label: "Godot 4 Web Export (web)" }],
    unity3d: [{ value: "webgl", label: "Unity WebGL (webgl)" }],
    ue5: [
      { value: "game", label: "UE5 Editor -game Pixel Streaming (game)" },
      { value: "player", label: "UE5 Packaged Player Pixel Streaming (player)" },
    ],
  };

  const els = {
    engineSelect: document.getElementById("engineSelect"),
    engineStatusPill: document.getElementById("engineStatusPill"),
    streamStatusPill: document.getElementById("streamStatusPill"),
    viewportHintText: document.getElementById("viewportHintText"),
    directOpenLink: document.getElementById("directOpenLink"),
    fullscreenLink: document.getElementById("fullscreenLink"),
    pixelFrame: document.getElementById("pixelFrame"),
    pixelFallback: document.getElementById("pixelFallback"),
    fallbackMessage: document.getElementById("fallbackMessage"),
    projectPathInput: document.getElementById("projectPathInput"),
    modeSelect: document.getElementById("modeSelect"),
    buildPathInput: document.getElementById("buildPathInput"),
    mapPathInput: document.getElementById("mapPathInput"),
    presetInput: document.getElementById("presetInput"),
    rebuildInput: document.getElementById("rebuildInput"),
    launchBtn: document.getElementById("launchBtn"),
    refreshBtn: document.getElementById("refreshBtn"),
    stopBtn: document.getElementById("stopBtn"),
    sessionIdText: document.getElementById("sessionIdText"),
    sessionStateText: document.getElementById("sessionStateText"),
    sessionTransportText: document.getElementById("sessionTransportText"),
    sessionStreamText: document.getElementById("sessionStreamText"),
    sessionPortText: document.getElementById("sessionPortText"),
    sessionSelect: document.getElementById("sessionSelect"),
    logOutput: document.getElementById("logOutput"),
  };

  const state = {
    engines: [],
    engine: "",
    sessions: [],
    activeSession: null,
  };

  const params = new URLSearchParams(window.location.search);
  if (params.get("embed") === "1") {
    document.body.classList.add("embedded-viewer");
  }

  function log(message) {
    const stamp = new Date().toLocaleTimeString();
    els.logOutput.textContent = `[${stamp}] ${message}\n` + els.logOutput.textContent;
  }

  async function api(path, options = {}) {
    const response = await fetch(path, {
      headers: { "Content-Type": "application/json", ...(options.headers || {}) },
      ...options,
    });
    const text = await response.text();
    let data = {};
    try {
      data = text ? JSON.parse(text) : {};
    } catch {
      data = { detail: text };
    }
    if (!response.ok) {
      throw new Error(data.detail || (data.errors && data.errors.join("; ")) || `HTTP ${response.status}`);
    }
    return data;
  }

  function setPill(el, text, kind) {
    el.textContent = text;
    el.className = `pill ${kind}`;
  }

  function renderModeOptions(engineId) {
    const items = MODE_OPTIONS[engineId] || [{ value: "web", label: "web" }];
    els.modeSelect.innerHTML = "";
    for (const item of items) {
      const opt = document.createElement("option");
      opt.value = item.value;
      opt.textContent = item.label;
      els.modeSelect.appendChild(opt);
    }
  }

  function renderSession(session) {
    state.activeSession = session || null;
    if (!session) {
      els.sessionIdText.textContent = "-";
      els.sessionStateText.textContent = "-";
      els.sessionTransportText.textContent = "-";
      els.sessionStreamText.textContent = "-";
      els.sessionPortText.textContent = "-";
      els.pixelFrame.hidden = true;
      els.pixelFrame.src = "about:blank";
      els.pixelFallback.hidden = false;
      els.directOpenLink.hidden = true;
      els.fullscreenLink.hidden = true;
      setPill(els.streamStatusPill, "Stream: idle", "muted");
      return;
    }

    els.sessionIdText.textContent = session.session_id || "-";
    els.sessionStateText.textContent = session.state || "-";
    els.sessionTransportText.textContent = session.streaming_transport || "-";
    els.sessionStreamText.textContent = session.stream_url || "-";
    els.sessionPortText.textContent = session.http_port ? String(session.http_port) : "-";

    if (session.stream_url && session.state !== "stopped") {
      if (els.pixelFrame.src !== session.stream_url) {
        els.pixelFrame.src = session.stream_url;
      }
      els.pixelFrame.hidden = false;
      els.pixelFallback.hidden = true;
      els.directOpenLink.href = session.stream_url;
      els.directOpenLink.hidden = false;
      els.fullscreenLink.hidden = false;
      els.viewportHintText.textContent = `${session.engine} (${session.mode}) 运行中 — 点击画面即可游玩`;
      setPill(els.streamStatusPill, `Stream: ${session.state}`, "ok");
    } else {
      els.pixelFrame.hidden = true;
      els.pixelFallback.hidden = false;
      els.directOpenLink.hidden = true;
      els.fullscreenLink.hidden = true;
      setPill(els.streamStatusPill, `Stream: ${session.state || "stopped"}`, "bad");
    }
  }

  function renderSessionList(sessions) {
    state.sessions = sessions || [];
    els.sessionSelect.innerHTML = "";
    if (!state.sessions.length) {
      const opt = document.createElement("option");
      opt.value = "";
      opt.textContent = "（暂无运行中会话）";
      els.sessionSelect.appendChild(opt);
      renderSession(null);
      return;
    }
    for (const s of state.sessions) {
      const opt = document.createElement("option");
      opt.value = s.session_id;
      opt.textContent = `${s.session_id} [${s.state}] :${s.http_port}`;
      els.sessionSelect.appendChild(opt);
    }
    const currentId = state.activeSession && state.activeSession.session_id;
    const picked = state.sessions.find((s) => s.session_id === currentId) || state.sessions[state.sessions.length - 1];
    els.sessionSelect.value = picked.session_id;
    renderSession(picked);
  }

  async function refreshEngine() {
    if (!state.engine) return;
    renderModeOptions(state.engine);
    try {
      const [status, viewerCfg, sessionList] = await Promise.all([
        api(`/api/engines/${encodeURIComponent(state.engine)}/status`),
        api(`/api/engines/${encodeURIComponent(state.engine)}/debug/viewer/config`),
        api(`/api/sessions?engine=${encodeURIComponent(state.engine)}`),
      ]);
      const available = Boolean(status.available);
      setPill(
        els.engineStatusPill,
        `Engine: ${available ? "ready" : "path needed"}`,
        available ? "ok" : "muted"
      );
      if (!els.projectPathInput.value.trim() && viewerCfg.default_project_path) {
        els.projectPathInput.value = viewerCfg.default_project_path;
      }
      renderSessionList(sessionList.sessions || []);
      els.fallbackMessage.textContent = available
        ? `${viewerCfg.display_name || state.engine} 已就绪，填写工程路径后点击「启动并在浏览器游玩」。`
        : `${viewerCfg.display_name || state.engine} 未检测到默认环境或工程，请填写工程/构建路径后启动。`;
    } catch (err) {
      setPill(els.engineStatusPill, "Engine: error", "bad");
      log(`刷新状态失败: ${err.message}`);
    }
  }

  async function launchGame() {
    if (!state.engine) return;
    els.launchBtn.disabled = true;
    els.launchBtn.textContent = "启动中...";
    try {
      const payload = {
        engine: state.engine,
        project_path: els.projectPathInput.value.trim(),
        mode: els.modeSelect.value,
        build_path: els.buildPathInput.value.trim(),
        map_path: els.mapPathInput.value.trim(),
        preset: els.presetInput.value.trim(),
        rebuild: els.rebuildInput.checked,
      };
      log(`启动 ${state.engine} (${payload.mode})...`);
      const result = await api("/api/sessions", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      if (!result.ok) {
        throw new Error((result.errors && result.errors.join("; ")) || "启动失败");
      }
      log(`会话已就绪: ${result.session_id} -> ${result.stream_url}`);
      await refreshEngine();
      const found = state.sessions.find((s) => s.session_id === result.session_id);
      if (found) {
        els.sessionSelect.value = found.session_id;
        renderSession(found);
      } else {
        renderSession(result);
      }
    } catch (err) {
      log(`启动失败: ${err.message}`);
      setPill(els.streamStatusPill, "Stream: error", "bad");
    } finally {
      els.launchBtn.disabled = false;
      els.launchBtn.textContent = "启动并在浏览器游玩";
    }
  }

  async function stopActiveSession() {
    const session = state.activeSession;
    if (!session || !session.session_id) return;
    try {
      await api(
        `/api/sessions/${encodeURIComponent(session.session_id)}?engine=${encodeURIComponent(state.engine)}`,
        { method: "DELETE" }
      );
      log(`已停止会话: ${session.session_id}`);
      await refreshEngine();
    } catch (err) {
      log(`停止会话失败: ${err.message}`);
    }
  }

  async function init() {
    try {
      const data = await api("/api/engines");
      state.engines = data.engines || [];
      els.engineSelect.innerHTML = "";
      for (const eng of state.engines) {
        const opt = document.createElement("option");
        opt.value = eng.engine_id;
        opt.textContent = eng.display_name || eng.engine_id;
        els.engineSelect.appendChild(opt);
      }
      const requestedEngine = params.get("engine");
      const requestedProject = params.get("project");
      if (requestedProject) {
        els.projectPathInput.value = requestedProject;
      }
      const matched = state.engines.find((e) => e.engine_id === requestedEngine);
      state.engine = matched
        ? matched.engine_id
        : (state.engines[0] && state.engines[0].engine_id) || "three_js";
      els.engineSelect.value = state.engine;
      await refreshEngine();
    } catch (err) {
      log(`初始化失败: ${err.message}`);
    }
  }

  els.engineSelect.addEventListener("change", () => {
    state.engine = els.engineSelect.value;
    els.projectPathInput.value = "";
    refreshEngine();
  });
  els.sessionSelect.addEventListener("change", () => {
    const found = state.sessions.find((s) => s.session_id === els.sessionSelect.value);
    renderSession(found || null);
  });
  els.launchBtn.addEventListener("click", launchGame);
  els.refreshBtn.addEventListener("click", refreshEngine);
  els.stopBtn.addEventListener("click", stopActiveSession);
  els.fullscreenLink.addEventListener("click", (event) => {
    event.preventDefault();
    if (els.pixelFrame.requestFullscreen) {
      els.pixelFrame.requestFullscreen().catch(() => {});
    }
  });

  init();
})();
