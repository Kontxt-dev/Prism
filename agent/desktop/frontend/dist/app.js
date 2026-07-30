const $ = (id) => document.getElementById(id);

function app() {
  return window.go?.desktop?.App;
}

function showError(msg) {
  const el = $("error");
  if (!msg) {
    el.classList.add("hidden");
    el.textContent = "";
    return;
  }
  el.textContent = msg;
  el.classList.remove("hidden");
}

function showSaved(msg) {
  const el = $("save-hint");
  if (!el) return;
  el.textContent = msg || "";
}

function showIntegrationHint(msg) {
  const el = $("integration-hint");
  if (!el) return;
  el.textContent = msg || "";
}

function setConnectedUI(connected) {
  $("pair-section").classList.toggle("hidden", connected);
  $("connected-section").classList.toggle("hidden", !connected);
  $("integrations-section")?.classList.toggle("hidden", !connected);
  const pill = $("status-pill");
  pill.textContent = connected ? "Online" : "Offline";
  pill.className = "pill " + (connected ? "pill-online" : "pill-offline");
}

function setAutoAttachUI(enabled) {
  const box = $("auto-attach");
  const state = $("auto-attach-state");
  if (box) box.checked = !!enabled;
  if (state) {
    state.textContent = enabled ? "ON" : "OFF";
    state.className = "pill " + (enabled ? "pill-online" : "pill-offline");
  }
}

async function refreshIntegrations() {
  const api = app();
  if (!api?.GetIntegrationsStatus) return;
  try {
    const st = await api.GetIntegrationsStatus();
    setAutoAttachUI(st.auto_attach !== false);
    if ($("active-project") && document.activeElement !== $("active-project")) {
      $("active-project").value = st.project_id || (await api.GetActiveProject?.()) || "";
    }
    $("cursor-status").textContent = st.cursor_enabled
      ? "Cursor: enabled (restart Cursor once after enable)"
      : "Cursor: not enabled";
    $("claude-status").textContent = st.claude_code_enabled
      ? "Claude Code: enabled (restart Claude Code once after enable)"
      : "Claude Code: not enabled";
  } catch (err) {
    showError(String(err));
  }
}

async function refresh() {
  const api = app();
  if (!api) {
    showError("Desktop bridge not ready. Restart Prism Agent.");
    return;
  }
  try {
    const status = await api.GetStatus();
    const input = $("api-url");
    if (document.activeElement !== input) {
      input.value = status.api_url || "";
    }
    $("device-id").textContent = status.device_id ? `Device ${status.device_id}` : "";
    $("last-message").textContent = status.last_message || "";
    $("file-count").textContent = status.file_count ?? "—";
    $("symbol-count").textContent = status.symbol_count ?? "—";
    setConnectedUI(!!status.connected);
    if (status.indexing) {
      $("last-message").textContent = status.last_message || "Indexing…";
    }
    if (status.connected) {
      await refreshIntegrations();
    }
  } catch (err) {
    showError(String(err));
  }
}

async function saveURL() {
  showError("");
  const api = app();
  if (!api) return;
  const value = $("api-url").value.trim();
  if (!value) {
    showError("Enter your Prism API URL first.");
    return;
  }
  try {
    await api.SetAPIURL(value);
    showSaved("Saved");
    $("api-url").value = value.replace(/\/+$/, "");
    await refresh();
    setTimeout(() => showSaved(""), 2500);
  } catch (err) {
    showError(String(err));
  }
}

async function init() {
  const api = app();
  if (!api) {
    setTimeout(init, 200);
    return;
  }
  try {
    if (api.GetVersion) {
      $("agent-version").textContent = await api.GetVersion();
    }
    if (window.runtime?.EventsOn) {
      window.runtime.EventsOn("prism:auto-attach", (enabled) => {
        setAutoAttachUI(!!enabled);
        showIntegrationHint(`Prism context: ${enabled ? "ON" : "OFF"}`);
      });
    }
    await refresh();
    setInterval(refresh, 5000);
  } catch (err) {
    showError(String(err));
  }
}

$("save-url").addEventListener("click", () => void saveURL());

$("api-url").addEventListener("keydown", (e) => {
  if (e.key === "Enter") {
    e.preventDefault();
    void saveURL();
  }
});

$("pair-btn").addEventListener("click", async () => {
  showError("");
  const api = app();
  if (!api) return;
  $("pair-btn").disabled = true;
  try {
    await saveURL();
    await api.PairWithCode($("pair-code").value.trim());
    $("pair-code").value = "";
    await refresh();
  } catch (err) {
    showError(String(err));
  } finally {
    $("pair-btn").disabled = false;
  }
});

$("disconnect-btn").addEventListener("click", async () => {
  showError("");
  const api = app();
  if (!api) return;
  try {
    await api.Disconnect();
    await refresh();
  } catch (err) {
    showError(String(err));
  }
});

$("open-web").addEventListener("click", async () => {
  const api = app();
  if (!api?.OpenDashboard) return;
  try {
    await api.OpenDashboard();
  } catch (err) {
    showError(String(err));
  }
});

$("auto-attach")?.addEventListener("change", async () => {
  const api = app();
  if (!api?.SetAutoAttach) return;
  try {
    const enabled = $("auto-attach").checked;
    await api.SetAutoAttach(enabled);
    setAutoAttachUI(enabled);
    showIntegrationHint(`Prism context: ${enabled ? "ON" : "OFF"}`);
  } catch (err) {
    showError(String(err));
  }
});

$("save-project")?.addEventListener("click", async () => {
  const api = app();
  if (!api?.SetActiveProject) return;
  try {
    await api.SetActiveProject($("active-project").value.trim());
    showIntegrationHint("Active project saved");
    await refreshIntegrations();
  } catch (err) {
    showError(String(err));
  }
});

$("enable-cursor")?.addEventListener("click", async () => {
  const api = app();
  if (!api?.EnableCursor) return;
  try {
    const msg = await api.EnableCursor();
    showIntegrationHint(msg);
    await refreshIntegrations();
  } catch (err) {
    showError(String(err));
  }
});

$("disable-cursor")?.addEventListener("click", async () => {
  const api = app();
  if (!api?.DisableCursor) return;
  try {
    const msg = await api.DisableCursor();
    showIntegrationHint(msg);
    await refreshIntegrations();
  } catch (err) {
    showError(String(err));
  }
});

$("enable-claude")?.addEventListener("click", async () => {
  const api = app();
  if (!api?.EnableClaudeCode) return;
  try {
    const msg = await api.EnableClaudeCode();
    showIntegrationHint(msg);
    await refreshIntegrations();
  } catch (err) {
    showError(String(err));
  }
});

$("disable-claude")?.addEventListener("click", async () => {
  const api = app();
  if (!api?.DisableClaudeCode) return;
  try {
    const msg = await api.DisableClaudeCode();
    showIntegrationHint(msg);
    await refreshIntegrations();
  } catch (err) {
    showError(String(err));
  }
});

document.addEventListener("DOMContentLoaded", init);
