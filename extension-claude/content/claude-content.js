// Content script for claude.ai. Mirrors chatgpt-content.js's architecture
// exactly (same pairing/context/auto-attach model via the shared
// background service worker) — only the DOM selectors differ.
//
// Confidence note: compose box / send button selectors are reasonably
// well-known Claude.ai patterns. The assistant-turn / completion-detection
// selectors are the least certain part of this file (Claude's message
// markup isn't as consistently documented as ChatGPT's data-testid
// attributes) — if auto-sync-back doesn't fire, this is the first place
// to check and correct against the live DOM (inspect a completed assistant
// message and update SELECTORS.assistantTurn / completionActionRow below).
// The manual "Sync last answer to Prism" button is the deliberate fallback
// for exactly this scenario.

const SELECTORS = {
  composeBox: [
    'div[contenteditable="true"].ProseMirror',
    'fieldset [contenteditable="true"]',
    'main [contenteditable="true"]',
    '[contenteditable="true"]',
  ],
  sendButton: [
    'button[aria-label="Send Message"]',
    'button[aria-label="Send message"]',
    'fieldset button[type="submit"]',
  ],
  assistantTurn: [
    ".font-claude-message",
    '[data-testid="conversation-turn"]',
    "main [data-is-streaming]",
  ],
  completionActionRow: [
    'button[aria-label="Copy"]',
    'button[data-testid="action-bar-copy"]',
  ],
};

function queryFirst(selectors, root = document) {
  for (const sel of selectors) {
    const el = root.querySelector(sel);
    if (el) return el;
  }
  return null;
}

function matchesAny(el, selectors) {
  if (!el) return false;
  return selectors.some((sel) => el.matches?.(sel) || el.closest?.(sel));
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

let currentSessionId = null;
let lastAssistantTurnCount = 0;
let pillEl = null;
let autoAttachEnabledCache = true;
let sendInFlight = false;

function insertIntoComposeBox(box, text) {
  box.focus();
  const ok = document.execCommand("insertText", false, text);
  if (!ok) {
    box.textContent = (box.textContent || "") + text;
    box.dispatchEvent(new InputEvent("input", { bubbles: true }));
  }
}

function readDraftText(box) {
  return (box.innerText || box.value || "").trim();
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

function renderPillLabel() {
  if (!pillEl || pillEl.dataset.state === "busy") return;
  pillEl.textContent = autoAttachEnabledCache ? "Prism: Auto ON" : "Prism: Auto OFF";
  pillEl.dataset.enabled = String(autoAttachEnabledCache);
}

function setPillState(state, label) {
  if (!pillEl) return;
  pillEl.dataset.state = state;
  pillEl.textContent = label || (autoAttachEnabledCache ? "Prism: Auto ON" : "Prism: Auto OFF");
  if (state === "ready" || state === "error") {
    setTimeout(() => {
      if (pillEl) pillEl.dataset.state = "idle";
      renderPillLabel();
    }, 2000);
  }
}

async function tick() {
  await new Promise((resolve) => requestAnimationFrame(resolve));
}

function triggerNativeSend(box) {
  sendInFlight = true;
  const sendBtn = queryFirst(SELECTORS.sendButton);
  if (sendBtn && !sendBtn.disabled && sendBtn.getAttribute("aria-disabled") !== "true") {
    sendBtn.click();
  } else {
    box.dispatchEvent(
      new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true })
    );
  }
  setTimeout(() => {
    sendInFlight = false;
  }, 400);
}

async function interceptAndSend(e) {
  if (sendInFlight) return;
  if (!autoAttachEnabledCache) return;

  const box = queryFirst(SELECTORS.composeBox);
  if (!box) return;
  const query = readDraftText(box);
  if (!query) return;

  e.preventDefault();
  e.stopPropagation();
  e.stopImmediatePropagation();

  setPillState("busy", "Attaching context…");

  const selected = await sendMessage({ type: "GET_SELECTED_PROJECT" });
  if (!selected?.ok || !selected.projectId) {
    setPillState("error", "No project selected — sent without context");
    triggerNativeSend(box);
    return;
  }

  const res = await sendMessage({
    type: "FETCH_CONTEXT",
    body: { project_id: selected.projectId, query },
  });

  if (res?.ok) {
    currentSessionId = res.data.session_id;
    insertIntoComposeBox(box, formatContextBlock(res.data));
    setPillState("ready", "Context attached");
  } else {
    setPillState("error", "Sent without context");
  }

  await tick();
  await tick();
  triggerNativeSend(box);
}

function handleKeydownCapture(e) {
  if (e.key !== "Enter" || e.shiftKey || e.isComposing) return;
  if (!matchesAny(e.target, SELECTORS.composeBox)) return;
  void interceptAndSend(e);
}

function handleClickCapture(e) {
  if (!matchesAny(e.target, SELECTORS.sendButton)) return;
  void interceptAndSend(e);
}

function mountPrismPill() {
  const existing = document.getElementById("prism-pill");
  if (existing) {
    pillEl = existing;
    return;
  }
  const box = queryFirst(SELECTORS.composeBox);
  if (!box) return;

  const pill = document.createElement("button");
  pill.id = "prism-pill";
  pill.type = "button";
  pill.dataset.state = "idle";
  pill.title = "Click to toggle auto-attaching Prism context to every message";
  pill.addEventListener("click", (e) => {
    e.preventDefault();
    void (async () => {
      autoAttachEnabledCache = !autoAttachEnabledCache;
      await sendMessage({ type: "SET_AUTO_ATTACH", enabled: autoAttachEnabledCache });
      renderPillLabel();
    })();
  });
  document.body.appendChild(pill);
  pillEl = pill;
  renderPillLabel();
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
    if (turns.length === lastAssistantTurnCount) return;

    lastAssistantTurnCount = turns.length;
    const summary = (lastTurn.innerText || "").slice(0, 4000);
    const sessionId = currentSessionId;
    currentSessionId = null;
    void sendMessage({ type: "COMPLETE_SESSION", sessionId, summary }).then((res) => {
      if (!res?.ok) {
        console.warn("[Prism] auto-sync failed:", res?.error || "unknown error");
      }
    });
  });
  observer.observe(document.body, { childList: true, subtree: true });
}

async function initAutoAttachState() {
  const res = await sendMessage({ type: "GET_AUTO_ATTACH" });
  autoAttachEnabledCache = res?.ok ? res.enabled : true;
  renderPillLabel();
}

function init() {
  mountPrismPill();
  mountManualSyncButton();
  watchForCompletion();
  void initAutoAttachState();

  document.addEventListener("keydown", handleKeydownCapture, true);
  document.addEventListener("click", handleClickCapture, true);

  const retry = setInterval(mountPrismPill, 1500);
  window.addEventListener("beforeunload", () => clearInterval(retry));
}

if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", init);
} else {
  init();
}
