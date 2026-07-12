const loadingEl = document.getElementById("loading");
const pairedEl = document.getElementById("paired");
const unpairedEl = document.getElementById("unpaired");
const deviceNameEl = document.getElementById("deviceName");
const codeInput = document.getElementById("codeInput");
const claimBtn = document.getElementById("claimBtn");
const unpairBtn = document.getElementById("unpairBtn");
const errorEl = document.getElementById("error");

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
  return new Promise((resolve) => chrome.runtime.sendMessage(msg, resolve));
}

async function refreshStatus() {
  showState("loading");
  const res = await sendMessage({ type: "GET_PAIR_STATUS" });
  if (res?.ok && res.paired) {
    deviceNameEl.textContent = res.deviceName || "Chrome Extension";
    showState("paired");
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
