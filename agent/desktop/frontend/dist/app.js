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

let lastFittedHeight = 0;

function fitWindowToContent() {
  const api = app();
  if (!api?.FitWindowToContent) return;
  const root = document.querySelector(".app");
  if (!root) return;
  const content = Math.ceil(root.getBoundingClientRect().height);
  const viewport = Math.ceil(window.innerHeight);
  if (!content || !viewport) return;
  if (Math.abs(content - lastFittedHeight) < 2) return;
  lastFittedHeight = content;
  try {
    api.FitWindowToContent(content, viewport);
  } catch (err) {}
}

function watchContentHeight() {
  const root = document.querySelector(".app");
  if (!root) return;
  if (typeof ResizeObserver === "function") {
    new ResizeObserver(() => fitWindowToContent()).observe(root);
  }
  fitWindowToContent();
  document.fonts?.ready.then(() => fitWindowToContent()).catch(() => {});
}

function showSaved(msg) {
  const el = $("save-hint");
  if (!el) return;
  el.textContent = msg || "";
}

function showStartupHint(msg) {
  const el = $("startup-hint");
  if (!el) return;
  el.textContent = msg || "";
  if (msg) setTimeout(() => { if (el.textContent === msg) el.textContent = ""; }, 3000);
}

async function refreshStartupSettings() {
  const api = app();
  const section = $("startup-section");
  if (!api || !section) return;

  const row = $("auto-launch-row");
  let hasAutoLaunch = false;
  try {
    hasAutoLaunch = !api.IsAutoLaunchSupported || (await api.IsAutoLaunchSupported());
    if (hasAutoLaunch) {
      $("auto-launch").checked = !!(await api.IsAutoLaunchEnabled());
    }
  } catch (err) {
    hasAutoLaunch = false;
  }
  row.classList.toggle("hidden", !hasAutoLaunch);
  section.classList.toggle("no-autolaunch", !hasAutoLaunch);

  try {
    const background = !!(await api.GetRunInBackground());
    $("run-background").checked = background;
    $("quit-btn").classList.toggle("hidden", !background);
  } catch (err) {
    showError(String(err));
  }
  section.classList.remove("hidden");
}

function setConnectedUI(connected) {
  $("pair-section").classList.toggle("hidden", connected);
  $("connected-section").classList.toggle("hidden", !connected);
  $("manual-repos-section").classList.toggle("hidden", !connected);
  const pill = $("status-pill");
  pill.textContent = connected ? "Online" : "Offline";
  pill.className = "pill " + (connected ? "pill-online" : "pill-offline");
}

function repoItemHTML(repo) {
  const branch = repo.branch ? ` · ${repo.branch}` : "";
  return `
    <span class="repo-item-info">
      <span class="name">${escapeHTML(repo.name)}${escapeHTML(branch)}</span>
      <span class="path">${escapeHTML(repo.path)}</span>
    </span>
    <button type="button" class="icon-btn" data-remove-repo="${escapeHTML(repo.path)}" title="Remove">✕</button>
  `;
}

function escapeHTML(str) {
  return String(str ?? "").replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  })[c]);
}

async function refreshManualRepos() {
  const api = app();
  if (!api?.ListManualRepos) return;
  try {
    const repos = (await api.ListManualRepos()) ?? [];
    const list = $("manual-repo-list");
    list.innerHTML = "";
    for (const repo of repos) {
      const li = document.createElement("li");
      li.className = "repo-item";
      li.innerHTML = repoItemHTML(repo);
      list.appendChild(li);
    }
    $("repo-count").textContent = repos.length;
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
    // Don't clobber the field while the user is editing or before they save.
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

function showClaudeCodeHint(msg) {
  const el = $("claude-code-hint");
  if (!el) return;
  el.textContent = msg || "";
  if (msg) setTimeout(() => { if (el.textContent === msg) el.textContent = ""; }, 3000);
}

async function refreshClaudeCode() {
  const api = app();
  const section = $("claude-code-section");
  if (!api?.ClaudeCodeStatus || !section) return;
  try {
    const status = await api.ClaudeCodeStatus();
    $("claude-code-pair").classList.toggle("hidden", !!status.paired);
    $("claude-code-connected").classList.toggle("hidden", !status.paired);
    if (status.paired) {
      $("claude-code-toggle").checked = !!status.enabled;
    }
    if (api.ClaudeCodeSkillStatus) {
      const skillStatus = await api.ClaudeCodeSkillStatus();
      $("claude-code-skill-toggle").checked = !!skillStatus.installed && !!skillStatus.enabled;
    }
    section.classList.remove("hidden");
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
    await refresh();
    await refreshManualRepos();
    await refreshStartupSettings();
    await refreshClaudeCode();
    watchContentHeight();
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

$("browse-repo-btn").addEventListener("click", async () => {
  showError("");
  const api = app();
  if (!api?.BrowseForRepoFolder) return;
  const btn = $("browse-repo-btn");
  btn.disabled = true;
  try {
    const path = await api.BrowseForRepoFolder();
    if (!path) return; // user cancelled
    await api.AddManualRepo(path);
    await refreshManualRepos();
    $("manual-repo-hint").textContent = "Added — will appear in Prism shortly";
    setTimeout(() => { $("manual-repo-hint").textContent = ""; }, 3000);
  } catch (err) {
    showError(String(err));
  } finally {
    btn.disabled = false;
  }
});

$("manual-repo-list").addEventListener("click", async (e) => {
  const btn = e.target.closest("[data-remove-repo]");
  if (!btn) return;
  const api = app();
  if (!api?.RemoveManualRepo) return;
  showError("");
  try {
    await api.RemoveManualRepo(btn.dataset.removeRepo);
    await refreshManualRepos();
  } catch (err) {
    showError(String(err));
  }
});

$("auto-launch").addEventListener("change", async (e) => {
  showError("");
  const api = app();
  const toggle = e.target;
  if (!api?.SetAutoLaunch) return;
  const wanted = toggle.checked;
  toggle.disabled = true;
  try {
    await api.SetAutoLaunch(wanted);
    showStartupHint(wanted
      ? "Prism Agent will start when you sign in"
      : "Removed from startup apps");
  } catch (err) {
    toggle.checked = !wanted;
    showError(String(err));
  } finally {
    toggle.disabled = false;
  }
});

$("run-background").addEventListener("change", async (e) => {
  showError("");
  const api = app();
  const toggle = e.target;
  if (!api?.SetRunInBackground) return;
  const wanted = toggle.checked;
  toggle.disabled = true;
  try {
    await api.SetRunInBackground(wanted);
    $("quit-btn").classList.toggle("hidden", !wanted);
    showStartupHint(wanted
      ? "Closing the window keeps indexing — reopen Prism Agent to come back"
      : "Closing the window now quits the agent");
  } catch (err) {
    toggle.checked = !wanted;
    showError(String(err));
  } finally {
    toggle.disabled = false;
  }
});

$("claude-code-pair-btn").addEventListener("click", async () => {
  showError("");
  const api = app();
  if (!api?.PairClaudeCode) return;
  const btn = $("claude-code-pair-btn");
  btn.disabled = true;
  try {
    await api.PairClaudeCode($("claude-code-code").value.trim());
    $("claude-code-code").value = "";
    await refreshClaudeCode();
    showClaudeCodeHint("Paired");
  } catch (err) {
    showError(String(err));
  } finally {
    btn.disabled = false;
  }
});

$("claude-code-toggle").addEventListener("change", async (e) => {
  showError("");
  const api = app();
  const toggle = e.target;
  if (!api?.SetClaudeCodeHookEnabled) return;
  const wanted = toggle.checked;
  toggle.disabled = true;
  try {
    await api.SetClaudeCodeHookEnabled(wanted);
    showClaudeCodeHint(wanted ? "Enabled — new Claude Code sessions will use Prism context" : "Disabled");
  } catch (err) {
    toggle.checked = !wanted;
    showError(String(err));
  } finally {
    toggle.disabled = false;
  }
});

$("claude-code-skill-toggle").addEventListener("change", async (e) => {
  showError("");
  const api = app();
  const toggle = e.target;
  if (!api?.SetClaudeCodeSkillEnabled) return;
  const wanted = toggle.checked;
  toggle.disabled = true;
  try {
    await api.SetClaudeCodeSkillEnabled(wanted);
    showClaudeCodeHint(wanted ? "Prism Concise enabled — use /prism-concise in a session" : "Prism Concise disabled");
  } catch (err) {
    toggle.checked = !wanted;
    showError(String(err));
  } finally {
    toggle.disabled = false;
  }
});

$("claude-code-unpair-btn").addEventListener("click", async () => {
  showError("");
  const api = app();
  if (!api?.UnpairClaudeCode) return;
  try {
    await api.UnpairClaudeCode();
    await refreshClaudeCode();
  } catch (err) {
    showError(String(err));
  }
});

$("quit-btn").addEventListener("click", async () => {
  const api = app();
  if (!api?.QuitApp) return;
  try {
    await api.QuitApp();
  } catch (err) {
    showError(String(err));
  }
});

document.addEventListener("DOMContentLoaded", init);
