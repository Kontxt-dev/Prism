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
    const repos = await api.ListManualRepos();
    const list = $("manual-repo-list");
    list.innerHTML = "";
    for (const repo of repos ?? []) {
      const li = document.createElement("li");
      li.className = "repo-item";
      li.innerHTML = repoItemHTML(repo);
      list.appendChild(li);
    }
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

document.addEventListener("DOMContentLoaded", init);
