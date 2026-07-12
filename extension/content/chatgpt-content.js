// Content script for chatgpt.com. DOM scraping against a third-party site is
// inherently fragile — OpenAI has changed the compose box (textarea ->
// ProseMirror contenteditable) and turn markup multiple times historically.
// All selectors are centralized here so future breakage is a one-file fix,
// and a manual fallback button is included from day one rather than added
// later, since auto-detection failing silently would be worse than no
// feature at all.

const SELECTORS = {
  composeBox: [
    "#prompt-textarea",
    '[data-testid="prompt-textarea"]',
    'form [contenteditable="true"]',
    "form textarea",
  ],
  sendButton: ['[data-testid="send-button"]', 'button[data-testid="fruitjuice-send-button"]'],
  assistantTurn: ['[data-testid^="conversation-turn-"]', "main [data-message-author-role]"],
  completionActionRow: [
    '[data-testid="copy-turn-action-button"]',
    'button[aria-label="Copy"]',
  ],
};

function queryFirst(selectors, root = document) {
  for (const sel of selectors) {
    const el = root.querySelector(sel);
    if (el) return el;
  }
  return null;
}

function sendMessage(msg) {
  return new Promise((resolve) => chrome.runtime.sendMessage(msg, resolve));
}

let currentSessionId = null;
let lastAssistantTurnCount = 0;

function insertIntoComposeBox(box, text) {
  box.focus();
  const ok = document.execCommand("insertText", false, text);
  if (!ok) {
    // Fallback for browsers/contexts where execCommand is unavailable.
    box.textContent = (box.textContent || "") + text;
    box.dispatchEvent(new InputEvent("input", { bubbles: true }));
  }
}

function readDraftText(box) {
  return (box.innerText || box.value || "").trim();
}

async function handlePrismClick(pill) {
  const box = queryFirst(SELECTORS.composeBox);
  if (!box) {
    setPillState(pill, "error", "Compose box not found");
    return;
  }
  const query = readDraftText(box);
  if (!query) {
    setPillState(pill, "error", "Type a question first");
    return;
  }

  setPillState(pill, "busy", "Fetching context…");
  const res = await sendMessage({
    type: "FETCH_CONTEXT",
    body: { project_name: null, query },
  });

  if (!res?.ok) {
    const reason = res?.error === "not_paired" ? "Not paired — open the popup" : "Could not fetch context";
    setPillState(pill, "error", reason);
    return;
  }

  currentSessionId = res.data.session_id;
  const contextBlock = formatContextBlock(res.data);
  insertIntoComposeBox(box, contextBlock);
  setPillState(pill, "ready", "Context added");
}

function formatContextBlock(data) {
  if (!data.symbols?.length) {
    return "";
  }
  const lines = data.symbols
    .slice(0, 6)
    .map((s) => `- ${s.qualified_name} (${s.file_path}:${s.lines})${s.summary ? " — " + s.summary : ""}`);
  return (
    `\n\n[Prism context — ${data.project_name}]\n` +
    lines.join("\n") +
    "\n[/Prism context]\n\n"
  );
}

function setPillState(pill, state, label) {
  pill.dataset.state = state;
  pill.textContent = label ? `Prism · ${label}` : "Prism";
  if (state === "ready" || state === "error") {
    setTimeout(() => {
      pill.dataset.state = "idle";
      pill.textContent = "Prism";
    }, 2500);
  }
}

function mountPrismPill() {
  if (document.getElementById("prism-pill")) return;
  const box = queryFirst(SELECTORS.composeBox);
  if (!box) return;

  const pill = document.createElement("button");
  pill.id = "prism-pill";
  pill.type = "button";
  pill.textContent = "Prism";
  pill.dataset.state = "idle";
  pill.addEventListener("click", (e) => {
    e.preventDefault();
    void handlePrismClick(pill);
  });
  document.body.appendChild(pill);
}

function mountManualSyncButton() {
  if (document.getElementById("prism-manual-sync")) return;
  const btn = document.createElement("button");
  btn.id = "prism-manual-sync";
  btn.type = "button";
  btn.textContent = "Sync last answer to Prism";
  btn.addEventListener("click", async () => {
    if (!currentSessionId) {
      btn.textContent = "No active Prism session";
      setTimeout(() => (btn.textContent = "Sync last answer to Prism"), 2000);
      return;
    }
    const turns = document.querySelectorAll(SELECTORS.assistantTurn.join(","));
    const lastTurn = turns[turns.length - 1];
    const summary = (lastTurn?.innerText || "").slice(0, 4000);
    if (!summary) {
      btn.textContent = "No answer found";
      setTimeout(() => (btn.textContent = "Sync last answer to Prism"), 2000);
      return;
    }
    const res = await sendMessage({ type: "COMPLETE_SESSION", sessionId: currentSessionId, summary });
    btn.textContent = res?.ok ? "Synced ✓" : "Sync failed";
    setTimeout(() => (btn.textContent = "Sync last answer to Prism"), 2000);
  });
  document.body.appendChild(btn);
}

function watchForCompletion() {
  const observer = new MutationObserver(() => {
    if (!currentSessionId) return;
    const turns = document.querySelectorAll(SELECTORS.assistantTurn.join(","));
    if (turns.length === 0) return;
    const lastTurn = turns[turns.length - 1];
    const hasCompletionMarker = queryFirst(SELECTORS.completionActionRow, lastTurn);
    if (!hasCompletionMarker) return;
    if (turns.length === lastAssistantTurnCount) return; // already handled this turn

    lastAssistantTurnCount = turns.length;
    const summary = (lastTurn.innerText || "").slice(0, 4000);
    const sessionId = currentSessionId;
    currentSessionId = null;
    void sendMessage({ type: "COMPLETE_SESSION", sessionId, summary });
  });
  observer.observe(document.body, { childList: true, subtree: true });
}

function init() {
  mountPrismPill();
  mountManualSyncButton();
  watchForCompletion();
  // Compose box mounts asynchronously on navigation; keep trying.
  const retry = setInterval(mountPrismPill, 1500);
  window.addEventListener("beforeunload", () => clearInterval(retry));
}

if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", init);
} else {
  init();
}
