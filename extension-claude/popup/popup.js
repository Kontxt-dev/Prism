const loadingEl = document.getElementById("loading");
const pairedEl = document.getElementById("paired");
const unpairedEl = document.getElementById("unpaired");
const deviceNameEl = document.getElementById("deviceName");
const codeInput = document.getElementById("codeInput");
const claimBtn = document.getElementById("claimBtn");
const unpairBtn = document.getElementById("unpairBtn");
const errorEl = document.getElementById("error");
const projectSelect = document.getElementById("projectSelect");
const projectHint = document.getElementById("projectHint");
const autoAttachToggle = document.getElementById("autoAttachToggle");

function showState(state) {
  loadingEl.classList.toggle("hidden", state !== "loading");
  pairedEl.classList.toggle("hidden", state !== "paired");
  unpairedEl.classList.toggle("hidden", state !== "unpaired");
}

function showError(message) {
  errorEl.textContent = message;
  errorEl.classList.remove("hidden");
}

function clearError() {
  errorEl.classList.add("hidden");
}

function sendMessage(msg) {
  return new Promise((resolve) => {
    if (typeof chrome === "undefined" || !chrome.runtime || !chrome.runtime.id) {
      resolve({ ok: false, error: "extension_context_lost" });
      return;
    }
    try {
      chrome.runtime.sendMessage(msg, (response) => {
        if (chrome.runtime.lastError) {
          resolve({ ok: false, error: chrome.runtime.lastError.message || "extension_context_lost" });
          return;
        }
        resolve(response);
      });
    } catch (err) {
      resolve({ ok: false, error: err instanceof Error ? err.message : "extension_context_lost" });
    }
  });
}

async function loadProjects() {
  projectHint.textContent = "Loading projects…";
  const res = await sendMessage({ type: "LIST_PROJECTS" });
  if (!res?.ok) {
    projectHint.textContent = "Could not load projects.";
    return;
  }
  const projects = res.data || [];
  projectSelect.innerHTML = "";
  if (projects.length === 0) {
    projectHint.textContent = "No projects connected yet — connect one in Kontxt first.";
    return;
  }

  const selected = await sendMessage({ type: "GET_SELECTED_PROJECT" });
  for (const project of projects) {
    const opt = document.createElement("option");
    opt.value = project.id;
    opt.textContent = project.name;
    if (project.id === selected?.projectId) opt.selected = true;
    projectSelect.appendChild(opt);
  }

  // No prior selection — default to the first project so the picker is never empty.
  if (!selected?.projectId) {
    await sendMessage({
      type: "SET_SELECTED_PROJECT",
      projectId: projects[0].id,
      projectName: projects[0].name,
    });
  }
  projectHint.textContent = "The extension will use this project for context.";
}

projectSelect.addEventListener("change", async () => {
  const opt = projectSelect.selectedOptions[0];
  if (!opt) return;
  await sendMessage({ type: "SET_SELECTED_PROJECT", projectId: opt.value, projectName: opt.textContent });
});

async function loadAutoAttach() {
  const res = await sendMessage({ type: "GET_AUTO_ATTACH" });
  autoAttachToggle.checked = res?.ok ? res.enabled : true;
}

autoAttachToggle.addEventListener("change", async () => {
  await sendMessage({ type: "SET_AUTO_ATTACH", enabled: autoAttachToggle.checked });
});

async function refreshStatus() {
  showState("loading");
  const res = await sendMessage({ type: "GET_PAIR_STATUS" });
  if (res?.ok && res.paired) {
    deviceNameEl.textContent = res.deviceName || "Chrome Extension";
    showState("paired");
    await loadProjects();
    await loadAutoAttach();
  } else {
    showState("unpaired");
  }
}

codeInput.addEventListener("input", () => {
  codeInput.value = codeInput.value.toUpperCase();
});

claimBtn.addEventListener("click", async () => {
  clearError();
  const code = codeInput.value.trim();
  if (!code) {
    showError("Enter a pairing code first.");
    return;
  }
  claimBtn.disabled = true;
  claimBtn.textContent = "Connecting…";
  const res = await sendMessage({ type: "CLAIM_CODE", code });
  claimBtn.disabled = false;
  claimBtn.textContent = "Connect";
  if (res?.ok) {
    await refreshStatus();
  } else {
    showError(res?.error || "Could not connect. Check the code and try again.");
  }
});

unpairBtn.addEventListener("click", async () => {
  await sendMessage({ type: "UNPAIR" });
  await refreshStatus();
});

void refreshStatus();
