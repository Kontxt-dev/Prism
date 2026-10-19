// Content script for claude.ai. Mirrors chatgpt-content.js's architecture
// exactly (same pairing/context/auto-attach model via the shared
// background service worker) — only the DOM selectors differ.
//
// Design note: Claude's message markup is not reliably documented and can
// change class names at any time (confirmed live: .font-claude-message
// doesn't exist — the real answer container is .standard-markdown, wrapping
// .font-claude-response-body paragraphs, found by live DOM inspection).
// Rather than trust a single guessed selector, completion detection is built
// to degrade gracefully through FOUR layered signals, ordered from
// "precise" to "can never get permanently stuck":
// 1. network-stream-end (PRIMARY, near-instant) — network-watcher.js (a
//    MAIN-world script, see manifest.json) observes the page's own fetch/
//    XHR calls to Claude's completion streaming endpoint and posts a
//    message the instant the stream actually closes. Independent of any
//    DOM/button guessing.
// 2. a completion-marker element (fast path, only works if the selector
//    happens to match)
// 3. a generic send/stop-button busy->idle toggle — does not depend on
//    message markup at all, only on the send button's disabled/aria-
//    disabled/label state
// 4. a per-session DOM-stability debounce anchored on whatever element was
//    resolved (assistantTurn selectors, with a structural fallback chain if
//    no selector matches anything — see resolveAnchorForSession), driven
//    off the extracted ANSWER TEXT changing (not raw DOM mutation) so
//    unrelated UI churn inside the anchor can't reset it forever
// 5. an absolute ceiling timer (FORCE_COMPLETE_MS): if a session is still
//    open after this long AND the send button is idle, force-sync whatever
//    text can be scraped from the page. This is the guarantee that no
//    session is EVER permanently stuck at "open" — worst case, sync-back is
//    slow, never silently broken. Should rarely fire now that signal 1 is
//    primary.
// All signals funnel through maybeCompleteSession(), which is dedupe-guarded
// against double-syncing, and are checked both on each MutationObserver tick
// AND on a periodic poll, so detection isn't 100% dependent on the observer
// firing at the right time.
// Multiple concurrent open sessions are tracked in a Map (openSessions), each
// anchored to a specific assistant-turn index captured at send time — this is
// what makes rapid-fire sends (asking a second question before the first
// finishes) resolve correctly instead of silently losing the first session.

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
  // Confirmed live: .standard-markdown wraps each rendered markdown block
  // inside an assistant message (contains .font-claude-response-body
  // paragraphs). Claude does not render the user's own message through this
  // class, so it is safely assistant-only without needing a role filter.
  // Confirmed live via outerHTML dump: Claude renders each message as
  // role="article" aria-label="Message N of M" — a stable, semantic,
  // accessibility-driven wrapper, present regardless of virtualized-list
  // internals or utility-class renaming. This wraps BOTH user and
  // assistant messages though, so text extraction must still avoid the
  // user's own bubble (data-user-message-bubble) — see extractAnswerText.
  assistantTurn: ['[role="article"][aria-label*="Message"]', ".standard-markdown", ".font-claude-message"],
  // Same selector as assistantTurn — .standard-markdown is the per-block
  // content wrapper (a single answer renders as MULTIPLE sibling
  // .standard-markdown blocks, one per structural section), not a whole-
  // turn wrapper. Defining this explicitly (previously missing here) lets
  // extractAnswerText collect every block instead of falling back to
  // whole-anchor innerText, which could include unrelated sibling chrome.
  assistantContent: [".standard-markdown", ".font-claude-message"],
  completionActionRow: [
    'button[aria-label="Copy"]',
    'button[aria-label="Copy text"]',
    'button[data-testid="action-bar-copy"]',
  ],
  // Last-resort structural fallback when assistantTurn matches nothing.
  chatContainer: ["main"],
};

const STABILITY_MS = 2000; // debounce window for the text-stability signal — must be long enough to distinguish "answer finished" from a brief pause mid-stream (confirmed via testing on ChatGPT: 450ms was too short and caused truncated captures)
const POLL_INTERVAL_MS = 3000; // safety-net poll cadence, independent of the MutationObserver
const MAX_SESSION_AGE_MS = 30 * 60 * 1000; // stop tracking (not force-complete) after this long
const FORCE_COMPLETE_MS = 18 * 1000; // absolute last-resort ceiling: force-sync once idle + this old, no matter what (should rarely fire now that network-stream-end is primary)
const MIN_ANSWER_TEXT_LEN = 40; // below this, treat as "not really an answer yet" (a real answer is virtually always longer; short UI chrome is not)

// Known UI chrome that sometimes ends up inside an anchor element's
// innerText (disclaimers, standing footer text) — stripped out so it can
// never be captured as if it were the actual answer. Shared list with
// chatgpt-content.js since fallback anchors on either site can end up
// grabbing the other site's-style disclaimer if markup changes unexpectedly.
const KNOWN_UI_CHROME = [
  "chatgpt can make mistakes. check important info.",
  "claude is ai and can make mistakes. please double-check responses.",
];

function queryFirst(selectors, root = document) {
  for (const sel of selectors) {
    const el = root.querySelector(sel);
    if (el) return el;
  }
  return null;
}

function collectMatchingBlocks(el, sel) {
  // The anchor itself may BE a content block (a leaf .standard-markdown
  // element, since assistantTurn anchors on the single last matched element)
  // rather than a wrapper containing them — querySelectorAll only searches
  // descendants, so on a leaf anchor it would find zero siblings. Search
  // from the parent (the turn-level container) instead so every sibling
  // block belonging to the same turn is collected, not just descendants of
  // whichever single block happened to be the anchor.
  const searchRoot = el.parentElement || el;
  const matches = [...searchRoot.querySelectorAll(sel)];
  if (searchRoot.matches?.(sel)) matches.unshift(searchRoot);
  if (matches.length > 0) return matches;
  // Parent search found nothing (unexpected shape) — fall back to
  // descendants of the anchor itself, or the anchor if it matches directly.
  const ownMatches = [...el.querySelectorAll(sel)];
  if (el.matches?.(sel)) ownMatches.unshift(el);
  return ownMatches;
}

function extractAnswerText(el) {
  if (!el) return "";
  // CRITICAL: a single answer commonly renders as MULTIPLE sibling content
  // blocks (one per structural section — a prose paragraph group, then a
  // separate block for a fenced code/diagram section, etc.), not one node
  // wrapping the whole message. Using querySelector (first-match-only) here
  // silently dropped every block after the first — confirmed as the cause
  // of real captured answers cutting off exactly at a diagram/code-block
  // boundary. Collect ALL matching blocks, in document order, and join them.
  for (const sel of SELECTORS.assistantContent || []) {
    const blocks = collectMatchingBlocks(el, sel);
    if (blocks.length > 0) {
      const raw = blocks
        .map((b) => (b.innerText || "").trim())
        .filter(Boolean)
        .join("\n\n");
      const normalized = raw.toLowerCase();
      if (KNOWN_UI_CHROME.some((chrome) => normalized === chrome)) return "";
      if (raw) return raw;
      break;
    }
  }
  // No content-block selector matched anything — fall back to the whole
  // anchor's text.
  const raw = (el.innerText || "").trim();
  const normalized = raw.toLowerCase();
  if (KNOWN_UI_CHROME.some((chrome) => normalized === chrome)) return "";
  return raw;
}

function queryAllTurns() {
  const all = document.querySelectorAll(SELECTORS.assistantTurn.join(","));
  // [role="article"] matches BOTH user and assistant message wrappers —
  // exclude any that contain the user's own message bubble (confirmed live:
  // data-testid="user-message" / data-user-message-bubble on that bubble),
  // so only assistant turns are ever anchored on.
  return [...all].filter((el) => !el.querySelector('[data-testid="user-message"], [data-user-message-bubble]'));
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

// Map<sessionId, TrackedSession>. TrackedSession: { sessionId, queryText,
// createdAt, anchorTurnEl, anchorIsFallback, lastMutationAt,
// lastTextSnapshot, completing, completed }
const openSessions = new Map();

// Set of assistant-turn elements already claimed by some tracked session —
// NOT a count comparison (see resolveAnchorForSession for why counts are
// unsafe under Claude's virtualized message list). Using a plain Set (not
// WeakSet) because we also need to iterate/inspect membership when picking
// the next unclaimed turn; entries are removed as their owning session
// completes or as they go stale, so this doesn't grow unbounded across a
// long-lived page session.
const claimedAnchors = new Set();

let pillEl = null;
let autoAttachEnabledCache = true;
let sendInFlight = false;
let idleSendButtonSignature = null;
let sendButtonWasBusy = false;

function insertIntoComposeBox(box, text) {
  box.focus();
  const ok = document.execCommand("insertText", false, text);
  if (!ok) {
    box.textContent = (box.textContent || "") + text;
    box.dispatchEvent(new InputEvent("input", { bubbles: true }));
  }
}

// Strips a previously-injected Prism context block out of captured text.
// Guards against that block ending up inside query_text — e.g. if the
// compose box still contains a just-injected block when a query is
// captured a second time (near-simultaneous/duplicate send triggers) —
// which otherwise pollutes query_text (and its embedding) with file-path
// noise instead of the user's actual question.
const CONTEXT_BLOCK_RE = /\n*\[Prism context — [\s\S]*?\[\/Prism context\]\n*/g;

function stripInjectedContextBlock(text) {
  return text.replace(CONTEXT_BLOCK_RE, "").trim();
}

function readDraftText(box) {
  const raw = (box.innerText || box.value || "").trim();
  return stripInjectedContextBlock(raw);
}

function _metricsFromData(data) {
  const pack = data.pack || {};
  if (pack.metrics && typeof pack.metrics === "object") return pack.metrics;
  const trace = data.retrieval_trace || {};
  if (trace.metrics && typeof trace.metrics === "object") return trace.metrics;
  return null;
}

function _formatRuntimeEvidence(logEvents) {
  if (!logEvents?.length) return null;
  const lines = logEvents.slice(0, 8).map((ev, i) => {
    const src = ev.source || "live";
    const provider = ev.provider || "logs";
    const title = String(ev.title || "event").replace(/\n/g, " ").slice(0, 120);
    let line = `${i + 1}. [${provider}/${src}] ${ev.level || "?"} ${ev.service || "?"} — ${title}`;
    if (ev.message) line += `\n   msg: ${String(ev.message).replace(/\n/g, " ").slice(0, 160)}`;
    if (ev.top_file) line += `\n   file: ${ev.top_file}`;
    return line;
  });
  return (
    "RUNTIME EVIDENCE (application logs):\n" +
    "Answer shape: lead with the matching live/memory card as the cause.\n" +
    lines.join("\n")
  );
}

function _formatLiveMetrics(metrics) {
  if (!metrics) return null;
  const has =
    (metrics.live_metrics && metrics.live_metrics.length) ||
    (metrics.alerts && metrics.alerts.length) ||
    (metrics.dashboards && metrics.dashboards.length) ||
    (metrics.panel_queries && metrics.panel_queries.length) ||
    (metrics.matched_panels && metrics.matched_panels.length) ||
    metrics.live_error ||
    metrics.status;
  if (!has) return null;
  const parts = [
    "LIVE METRICS (Grafana / Prometheus):",
    "Lead with series/alerts for live numbers; for dashboard inventory use title/UID/panels below.",
    `status=${metrics.status || "unknown"}`,
  ];
  for (const d of (metrics.dashboards || []).slice(0, 8)) {
    if (!d || typeof d !== "object") continue;
    parts.push(
      `- ${(d.title || "dashboard")}${d.uid ? " uid=" + d.uid : ""}${d.url ? " (" + d.url + ")" : ""}`
    );
  }
  for (const p of (metrics.panel_queries || []).slice(0, 12)) {
    if (!p || typeof p !== "object") continue;
    const dash = p.dashboard_title || p.dashboard_uid || "?";
    parts.push(`- [${dash}] ${p.title || "panel"}: \`${String(p.expr || "").slice(0, 120)}\``);
  }
  for (const item of (metrics.live_metrics || []).slice(0, 6)) {
    if (!item || typeof item !== "object") continue;
    if (item.error) parts.push(`- ${item.label || "metric"}: error=${item.error}`);
    else parts.push(`- ${item.label || "metric"}: last=${item.last}`);
  }
  for (const a of (metrics.alerts || []).slice(0, 5)) {
    if (a && typeof a === "object") {
      parts.push(`- alert [${a.status || a.state || "?"}] ${a.title || a.name || "alert"}`);
    }
  }
  return parts.join("\n");
}

function formatContextBlock(data) {
  const logEvents = data.log_events || data.pack?.runtime_evidence?.events || [];
  const metrics = _metricsFromData(data);
  const metricsBlock = _formatLiveMetrics(metrics);
  const logsBlock = _formatRuntimeEvidence(logEvents);
  if (
    !data.symbols?.length &&
    !data.memories?.length &&
    !data.pack?.definitions?.length &&
    !logsBlock &&
    !metricsBlock
  ) {
    return "";
  }
  let instructions =
    data.instructions ||
    "Answer ONLY using the Prism evidence below. Cite file paths and line ranges. If evidence is thin, say so — do not invent modules.";
  if (logsBlock) {
    instructions +=
      " When RUNTIME EVIDENCE is present: lead with the matching log cause; never claim logs are missing.";
  }
  if (metricsBlock) {
    instructions +=
      " When LIVE METRICS is present: lead with series/alerts/dashboards (title/UID/panels); never claim monitoring access is missing.";
  }
  const conf =
    typeof data.confidence === "number"
      ? `confidence=${data.confidence.toFixed(2)}`
      : null;
  const scaffoldMode = data.mode === "scaffold";
  const headerBits = [
    data.project_name,
    data.query_class ? `class=${data.query_class}` : null,
    conf,
    logsBlock ? "logs" : null,
    metricsBlock ? "metrics" : null,
    logsBlock || metricsBlock ? "incident" : null,
    scaffoldMode
      ? "mode=scaffold"
      : data.answerability && data.answerability.answerable === false
      ? "insufficient"
      : null,
  ].filter(Boolean);

  const renderSymbol = (s) => {
    const header = `- ${s.qualified_name} (${s.file_path}:${s.lines})${s.summary ? " — " + s.summary : ""}`;
    return s.code ? `${header}\n\`\`\`\n${s.code}\n\`\`\`` : header;
  };

  const docsSymbols = [];
  const sharedSymbols = [];
  const analogousSymbols = [];
  if (scaffoldMode) {
    for (const s of data.symbols || []) {
      const channels = s.match_channels || [];
      if (channels.includes("scaffold_docs")) docsSymbols.push(s);
      else if (channels.includes("scaffold_shared")) sharedSymbols.push(s);
      else analogousSymbols.push(s);
    }
  }

  const evidence = (scaffoldMode ? analogousSymbols : data.symbols || [])
    .slice(0, 10)
    .map(renderSymbol);

  const definitions = (data.pack?.definitions || []).slice(0, 8).map((d) => {
    const header = `- ${d.qualified_name || d.kind || "def"} (${d.file_path}:${d.start_line}-${d.end_line})`;
    return d.chunk_text ? `${header}\n\`\`\`\n${d.chunk_text}\n\`\`\`` : header;
  });

  const uncovered = (data.pack?.coverage?.uncovered_entities || data.answerability?.missing_entities || [])
    .slice(0, 6)
    .map((u) => `- ${u}`);

  const uncoveredObl = (data.pack?.coverage?.uncovered_obligations || data.answerability?.uncovered_obligations || [])
    .slice(0, 6)
    .map((u) => {
      if (typeof u === "string") return `- ${u}`;
      return `- ${u.id || "?"}${u.description ? `: ${u.description}` : ""}`;
    });

  const memories = (data.memories || []).slice(0, 5).map((m) => {
    const who = m.provider ? `[${m.provider}] ` : "";
    if (m.kind === "fact" || m.fact_text) {
      return `- FACT: ${who}${m.fact_text || m.text || ""}`;
    }
    const body = m.response_summary || m.query_text || "";
    return `- prior Q: ${who}${body}`;
  });

  const work = (data.work_items || []).slice(0, 4).map((w) => {
    if (w.kind === "work_code_target") {
      return `- code target: ${w.file_path || "?"}${w.reason ? ` (${w.reason})` : ""}`;
    }
    return `- ${w.key || "work"}: ${w.title || ""}${w.status ? ` [${w.status}]` : ""}`;
  });

  const warnings = (data.warnings || []).slice(0, 4).map((w) => `- ${w}`);

  const factLines = memories.filter((m) => m.includes("FACT:"));
  const priorLines = memories.filter((m) => !m.includes("FACT:"));

  const evidenceLabel = scaffoldMode ? "ANALOGOUS EXISTING FEATURES" : "PRIMARY EVIDENCE";
  const sections = [
    `RULES: ${instructions}`,
    logsBlock,
    metricsBlock,
    evidence.length ? `${evidenceLabel}:\n${evidence.join("\n\n")}` : null,
    definitions.length ? `DEFINITIONS (followed):\n${definitions.join("\n\n")}` : null,
    ...(scaffoldMode
      ? [
          sharedSymbols.length
            ? `SHARED UTILITIES & TYPES:\n${sharedSymbols.slice(0, 8).map(renderSymbol).join("\n\n")}`
            : null,
          docsSymbols.length
            ? `PROJECT CONVENTIONS / DOCS:\n${docsSymbols.slice(0, 6).map(renderSymbol).join("\n\n")}`
            : null,
        ]
      : [
          uncovered.length ? `UNCOVERED ENTITIES:\n${uncovered.join("\n")}` : null,
          uncoveredObl.length ? `UNCOVERED OBLIGATIONS:\n${uncoveredObl.join("\n")}` : null,
        ]),
    factLines.length ? `VERIFIED FACTS (Prism memory):\n${factLines.join("\n")}` : null,
    priorLines.length ? `RELATED PRIOR QUERIES (not authoritative):\n${priorLines.join("\n")}` : null,
    work.length ? `RELATED WORK:\n${work.join("\n")}` : null,
    warnings.length ? `WARNINGS:\n${warnings.join("\n")}` : null,
  ].filter(Boolean);

  return (
    `\n\n[Prism context — ${headerBits.join(" | ")}]\n` +
    sections.join("\n\n") +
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

// --- Completion detection -------------------------------------------------

function isLikelyHidden(el) {
  // className can be a string or (rarely, on SVG elements) an SVGAnimatedString.
  const className = typeof el.className === "string" ? el.className : "";
  if (/\bprint:hidden\b|\bhidden\b|\bsr-only\b/.test(className)) return true;
  if (el.getAttribute?.("aria-hidden") === "true") return true;
  if (el.hidden) return true;
  // offsetParent is null for display:none elements (and fixed-position ones,
  // but those are rare for content containers) — a cheap, reliable-enough
  // visibility check without forcing a full getComputedStyle recalculation.
  if ("offsetParent" in el && el.offsetParent === null && el !== document.body) return true;
  return false;
}

function findLongestTextBlock(root) {
  // Broadest-possible fallback: no assumption about class names — walk every
  // element under root and return whichever has the most direct text
  // content. This assumption FAILS on a page with a long sidebar/nav (e.g.
  // Claude's chat-history list, which easily out-lengths a short answer) —
  // confirmed by a real captured session that grabbed the sidebar instead
  // of the answer. So this must exclude nav/sidebar landmarks explicitly,
  // not just rely on scoping to <main> (which may not exist/match at the
  // time this runs, silently falling back to document.body = whole page).
  const composeBox = queryFirst(SELECTORS.composeBox);
  const excludedLandmarks = document.querySelectorAll("nav, aside, [role='navigation'], [role='complementary']");
  let best = null;
  let bestLen = 0;
  const candidates = root.querySelectorAll("div, p, article, section");
  for (const el of candidates) {
    if (composeBox && (el === composeBox || el.contains(composeBox) || composeBox.contains(el))) {
      continue;
    }
    if ([...excludedLandmarks].some((landmark) => landmark === el || landmark.contains(el))) {
      continue;
    }
    if (isLikelyHidden(el)) continue;
    const len = (el.innerText || "").length;
    if (len > bestLen) {
      bestLen = len;
      best = el;
    }
  }
  return bestLen >= MIN_ANSWER_TEXT_LEN ? best : null;
}

function resolveAnchorForSession(tracked) {
  // isConnected check is required — React commonly replaces a message's DOM
  // subtree wholesale (rather than mutating in place) once streaming
  // finishes and action buttons attach, which detaches our previously
  // cached anchor from the document. A detached element's innerText can
  // read back empty even though the page visibly shows the answer, which is
  // exactly what caused captured sessions with a valid-looking anchor but
  // zero extracted text. Always re-resolve if the cached node is stale.
  if (tracked.anchorTurnEl && !tracked.anchorIsFallback && tracked.anchorTurnEl.isConnected) {
    return tracked.anchorTurnEl;
  }
  if (tracked.anchorTurnEl && !tracked.anchorTurnEl.isConnected) {
    claimedAnchors.delete(tracked.anchorTurnEl); // stale claim — release it so it can't block anything
    tracked.anchorTurnEl = null;
  }

  // CONFIRMED BUG (fixed here): this used to compare queryAllTurns().length
  // against a turn COUNT captured at send time. That's unsafe on Claude
  // because its message list is virtualized — older turns can be UNMOUNTED
  // from the DOM as new ones stream in, so the live count is not
  // monotonically increasing relative to a stale baseline. This broke every
  // question after the first in a multi-turn conversation: the count-based
  // "did a new turn appear" check could permanently fail to trigger, so
  // resolution fell through to unreliable structural fallbacks that tended
  // to re-surface old/wrong content.
  //
  // Fixed by tracking IDENTITY instead of COUNT: pick the first currently-
  // mounted assistant turn that isn't already claimed by another session.
  // This is correct regardless of how many turns are mounted or unmounted,
  // since it's checking "which of these elements is mine" rather than
  // "how many elements exist now vs before."
  const turns = queryAllTurns();
  const unclaimed = turns.find((t) => !claimedAnchors.has(t));
  if (unclaimed) {
    tracked.anchorTurnEl = unclaimed;
    tracked.anchorIsFallback = false;
    claimedAnchors.add(unclaimed);
    return unclaimed;
  }

  if (tracked.anchorTurnEl && tracked.anchorTurnEl.isConnected) return tracked.anchorTurnEl; // keep prior fallback until a real match appears

  // CONFIRMED BUG: Claude's message list is virtualized (data-index="0" /
  // aria-setsize="2" aria-posinset="1" in the live DOM) — while the
  // assistant is still "Thinking..." (extended thinking, before any answer
  // text exists), only the USER's role="article" is mounted at all. If the
  // fallback below is allowed to run at this point, it anchors on the whole
  // feed container (which only contains the user's own message so far),
  // and stability trivially triggers on that static, answer-free snapshot
  // seconds after send — completing with the question, not the answer.
  // Block all fallback paths until an assistant article actually exists
  // (i.e. an unfiltered article whose aria-posinset is beyond every
  // article that contains the user's own message bubble).
  const allArticles = [...document.querySelectorAll('[role="article"][aria-label*="Message"]')];
  const hasAssistantArticle = allArticles.some(
    (a) => !a.querySelector('[data-testid="user-message"], [data-user-message-bubble]')
  );
  if (allArticles.length > 0 && !hasAssistantArticle) {
    return null; // only the user's own turn exists so far — not ready
  }

  // Structural fallback #1: none of the assistantTurn selectors matched
  // anything new since this session's send. Try the chat container's
  // current last child — works if messages are simple siblings.
  //
  // CONFIRMED BUG: on Claude, <main>'s actual last DOM child was a hidden
  // print-layout / sidebar-clone div (class "shrink-0 print:hidden",
  // isConnected but not visually rendered) containing the ENTIRE chat
  // history sidebar text — not the answer. It passed the length check and
  // got captured wholesale. isLikelyHidden() below rejects any candidate
  // that isn't actually visible, which this and any similar off-screen
  // duplicate content would fail.
  const container = queryFirst(SELECTORS.chatContainer);
  const lastChild = container?.lastElementChild;
  if (
    lastChild &&
    !isLikelyHidden(lastChild) &&
    (lastChild.innerText || "").trim().length >= MIN_ANSWER_TEXT_LEN
  ) {
    tracked.anchorTurnEl = lastChild;
    tracked.anchorIsFallback = true;
    return lastChild;
  }

  // Structural fallback #2: scan the whole page for the single element with
  // the most text — makes zero assumptions about DOM structure. Kept as
  // last resort since it's O(n) over every div/p on the page.
  const longest = findLongestTextBlock(container || document.body);
  if (longest) {
    tracked.anchorTurnEl = longest;
    tracked.anchorIsFallback = true;
    return longest;
  }

  return null;
}

function isSendButtonBusy(btn) {
  if (!btn) return false;
  if (btn.disabled || btn.getAttribute("aria-disabled") === "true") return true;
  const label = (btn.getAttribute("aria-label") || btn.textContent || "").trim().toLowerCase();
  return label.includes("stop");
}

function describeButtonState(btn) {
  if (!btn) return "no button found";
  return JSON.stringify({
    ariaLabel: btn.getAttribute("aria-label"),
    disabled: btn.disabled,
    ariaDisabled: btn.getAttribute("aria-disabled"),
    dataTestid: btn.getAttribute("data-testid"),
    className: btn.className,
    text: (btn.textContent || "").trim().slice(0, 40),
  });
}

function updateSendButtonBusyState() {
  const btn = queryFirst(SELECTORS.sendButton);
  if (!btn) return;
  if (idleSendButtonSignature === null && !isSendButtonBusy(btn)) {
    idleSendButtonSignature = (btn.getAttribute("aria-label") || btn.textContent || "").trim().toLowerCase();
  }
  const busyNow = isSendButtonBusy(btn);
  if (busyNow !== sendButtonWasBusy) {
    console.info("[PRISM-SYNC] send button state changed, busy:", busyNow, "|", describeButtonState(btn));
  }
  if (busyNow) {
    sendButtonWasBusy = true;
    return;
  }
  if (!sendButtonWasBusy) return;
  // Transition busy -> idle: complete the oldest still-open session (FIFO —
  // Claude streams one response at a time, so this is a safe attribution).
  sendButtonWasBusy = false;
  const oldest = [...openSessions.values()]
    .filter((t) => !t.completed && !t.completing)
    .sort((a, b) => a.createdAt - b.createdAt)[0];
  if (oldest) void maybeCompleteSession(oldest, "button-toggle");
}

function isSessionDone(tracked, anchorEl) {
  // NOTE: the completionActionRow marker (Copy button) is NOT used here.
  // Confirmed via repeated live testing (on the ChatGPT twin of this file):
  // the site attaches a separate Copy button to EACH individual code
  // block/fence inside a message, not one marker for the whole message.
  // Any answer containing a code block gets its marker satisfied the
  // moment that one block finishes rendering — long before later
  // paragraphs/blocks in the same answer stream in. This caused real
  // captures to cut off mid-answer within 2-3 seconds, repeatedly, even
  // after gating on send-button-idle (which is itself not reliably
  // synchronized with the marker's appearance). Text-stability and the
  // force-ceiling below are the only signals actually verified safe.
  //
  // Drive stability off the extracted ANSWER TEXT changing, not off raw DOM
  // mutations anywhere inside the anchor subtree. The anchor (a whole
  // message-turn wrapper) commonly contains action-button rows, hover
  // states, or other UI chrome that keeps re-rendering long after the
  // answer text itself has stopped changing — with mutation-based tracking
  // that unrelated churn resets the debounce forever and stability never
  // fires. Comparing the text snapshot instead is immune to that.
  const currentText = extractAnswerText(anchorEl);
  const hasEnoughText = currentText.length >= MIN_ANSWER_TEXT_LEN;
  const now = Date.now();
  if (currentText !== tracked.lastTextSnapshot) {
    tracked.lastTextSnapshot = currentText;
    tracked.lastMutationAt = now;
  }
  if (
    hasEnoughText &&
    tracked.lastMutationAt !== 0 &&
    now - tracked.lastMutationAt >= STABILITY_MS
  ) {
    return { done: true, reason: "stability" };
  }
  // Absolute ceiling: the send button is confirmed idle (not mid-stream) and
  // this session has been open unusually long — sync whatever text exists
  // rather than risk staying stuck forever if signals 1-3 never fire due to
  // a markup change on Claude's end.
  const sendBtn = queryFirst(SELECTORS.sendButton);
  if (
    !isSendButtonBusy(sendBtn) &&
    Date.now() - tracked.createdAt >= FORCE_COMPLETE_MS
  ) {
    return { done: true, reason: "force-ceiling" };
  }
  return { done: false, reason: null };
}

async function maybeCompleteSession(tracked, reason) {
  console.info("[PRISM-SYNC] maybeCompleteSession called:", tracked.sessionId, "| reason:", reason, "| already completing:", tracked.completing, "| already completed:", tracked.completed);
  if (tracked.completing || tracked.completed) return;
  const isForceCeiling = reason === "force-ceiling" || reason === "force-ceiling-no-anchor";
  tracked.completing = true;
  // Always go through resolveAnchorForSession (not tracked.anchorTurnEl
  // directly) — it has its own freshness/isConnected check, so a detached
  // cached node never gets used to extract text here.
  const anchorEl = resolveAnchorForSession(tracked);
  const summary = extractAnswerText(anchorEl);
  if (!summary && !isForceCeiling) {
    tracked.completing = false; // nothing to sync yet — retry on a later tick
    return;
  }
  // At the force ceiling, sync even an empty/best-effort summary rather than
  // keep retrying forever — this is what guarantees no session stays "open"
  // permanently, even in the worst case where no text can be found at all.
  const finalSummary =
    summary ||
    "(Prism could not automatically capture the answer text — use the manual sync button next time, or check this conversation directly.)";
  console.info("[PRISM-SYNC] attempting complete:", tracked.sessionId, "| reason:", reason, "| text length:", finalSummary.length);
  const res = await sendMessage({ type: "COMPLETE_SESSION", sessionId: tracked.sessionId, summary: finalSummary });
  if (res?.ok) {
    console.info("[PRISM-SYNC] ✅ completed:", tracked.sessionId);
    tracked.completed = true;
    openSessions.delete(tracked.sessionId);
  } else {
    console.warn("[PRISM-SYNC] ❌ complete FAILED:", tracked.sessionId, "| error:", res?.error || "unknown error", "| reason:", reason);
    tracked.completing = false; // allow retry on a later poll tick
  }
}

// --- Network-level completion signal ----------------------------------
// network-watcher.js (a MAIN-world script, see manifest.json) observes the
// page's own fetch/XHR calls to Claude's completion streaming endpoint and
// posts a message the instant the stream actually closes — this is near-
// instant and independent of any DOM/button guessing. We only listen here;
// text extraction still happens from the DOM as before.

function handleNetworkWatcherMessage(event) {
  if (event.source !== window || event.origin !== window.location.origin) return;
  const data = event.data;
  if (!data || data.source !== "prism-network-watcher") return;

  if (data.type === "STREAM_COMPLETE") {
    console.info("[PRISM-SYNC] network stream complete signal (hint only, not authoritative):", data.reason);
    // NOT used to complete a session directly — confirmed via live testing
    // that the underlying stream can report "done" before the DOM has
    // finished rendering/animating the full answer, which caused real
    // truncated captures (e.g. a session cut off mid-word after only ~330
    // of a much longer answer on ChatGPT). Downgraded to a poll trigger
    // only: it makes the next few checks happen sooner via
    // pollOpenSessions, but actual completion still requires the marker or
    // genuine DOM text-stability signals in isSessionDone.
    if (openSessions.size > 0) pollOpenSessions();
  }
}

function pruneStaleSessions() {
  const now = Date.now();
  for (const [id, tracked] of openSessions) {
    if (tracked.completed) {
      openSessions.delete(id);
      continue;
    }
    if (now - tracked.createdAt > MAX_SESSION_AGE_MS) {
      console.warn("[Prism] giving up on stale session (still open server-side):", id);
      openSessions.delete(id);
    }
  }
}

function pollOpenSessions() {
  if (openSessions.size === 0) return;
  updateSendButtonBusyState();
  for (const tracked of openSessions.values()) {
    if (tracked.completing || tracked.completed) continue;
    const anchorEl = resolveAnchorForSession(tracked);
    if (!anchorEl) {
      console.info(
        "[PRISM-SYNC] poll:",
        tracked.sessionId,
        "| no anchor resolved yet | age(s):",
        Math.round((Date.now() - tracked.createdAt) / 1000)
      );
      // No assistantTurn match AND no chat container found at all — cannot
      // resolve any anchor. Fall back to completing on the send button
      // alone once idle + past the ceiling, using empty text as last resort.
      if (
        !isSendButtonBusy(queryFirst(SELECTORS.sendButton)) &&
        Date.now() - tracked.createdAt >= FORCE_COMPLETE_MS
      ) {
        void maybeCompleteSession(tracked, "force-ceiling-no-anchor");
      }
      continue;
    }
    const { done, reason } = isSessionDone(tracked, anchorEl);
    const extractedText = extractAnswerText(anchorEl);
    console.info(
      "[PRISM-SYNC] poll:",
      tracked.sessionId,
      "| anchor found, fallback:",
      !!tracked.anchorIsFallback,
      "| anchorClass:",
      anchorEl.className,
      "| anchor.innerText.length:",
      (anchorEl.innerText || "").length,
      "| extractAnswerText length:",
      extractedText.length,
      "| done:",
      done,
      done ? `(${reason})` : "",
      "| age(s):",
      Math.round((Date.now() - tracked.createdAt) / 1000)
    );
    if (done) void maybeCompleteSession(tracked, reason);
  }
  pruneStaleSessions();
}

// --- Send interception ------------------------------------------------------

async function interceptAndSend(e) {
  if (sendInFlight) return; // this is our own re-triggered send — let it proceed natively
  if (!autoAttachEnabledCache) return; // user turned auto-attach off — don't touch anything

  const box = queryFirst(SELECTORS.composeBox);
  if (!box) return;
  const query = readDraftText(box);
  if (!query) return; // empty message — let native validation handle it

  // We're taking over this send: stop the native handler now, before any awaits.
  e.preventDefault();
  e.stopPropagation();
  e.stopImmediatePropagation();

  setPillState("busy", "Attaching context…");

  const selected = await sendMessage({ type: "GET_SELECTED_PROJECT" });
  if (!selected?.ok || !selected.projectId) {
    // No project selected — never block the user's message over this.
    setPillState("error", "No project selected — sent without context");
    triggerNativeSend(box);
    return;
  }

  const res = await sendMessage({
    type: "FETCH_CONTEXT",
    body: { project_id: selected.projectId, query },
  });

  if (res?.ok) {
    const sessionId = res.data.session_id;
    openSessions.set(sessionId, {
      sessionId,
      queryText: query,
      createdAt: Date.now(),
      anchorTurnEl: null,
      anchorIsFallback: false,
      lastMutationAt: 0,
      lastTextSnapshot: "",
      completing: false,
      completed: false,
    });
    console.info("[PRISM-SYNC] session tracked:", sessionId, "| openSessions size:", openSessions.size);
    insertIntoComposeBox(box, formatContextBlock(res.data));
    setPillState("ready", "Context attached");
  } else {
    console.warn("[PRISM-SYNC] context fetch failed, no session tracked:", res?.error);
    // Fetch failed (not paired, context lost, backend error, etc.) — send as typed rather than block.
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
    const openList = [...openSessions.values()].filter((t) => !t.completed);
    const tracked = openList.sort((a, b) => b.createdAt - a.createdAt)[0];
    if (!tracked) {
      btn.textContent = "No active Prism session";
      setTimeout(() => (btn.textContent = "Sync last answer to Prism"), 2000);
      return;
    }
    // Force a fresh anchor resolution rather than trusting a stale/fallback
    // one, so a manual click after more content has rendered gets the best
    // available text rather than whatever was guessed earlier. Only clears
    // a FALLBACK anchor (never confirmed as this session's real turn) — a
    // real, already-claimed anchor must be kept as-is, since re-resolving
    // from scratch would skip it (already in claimedAnchors) and incorrectly
    // hunt for a different, unclaimed turn instead of just re-reading the
    // same correct one.
    if (tracked.anchorIsFallback) {
      tracked.anchorTurnEl = null;
      tracked.anchorIsFallback = false;
    }
    const anchorEl = resolveAnchorForSession(tracked);
    const summary = extractAnswerText(anchorEl);
    if (!summary) {
      btn.textContent = "No answer found";
      setTimeout(() => (btn.textContent = "Sync last answer to Prism"), 2000);
      return;
    }
    await maybeCompleteSession(tracked, "manual");
    btn.textContent = tracked.completed ? "Synced ✓" : "Sync failed";
    setTimeout(() => (btn.textContent = "Sync last answer to Prism"), 2000);
  });
  document.body.appendChild(btn);
}

function watchForCompletion() {
  // Deliberately does not gate on which element a mutation record targeted —
  // isSessionDone() now compares the extracted ANSWER TEXT itself against
  // its last snapshot to decide whether the mutation was meaningful, so
  // simply re-checking on every mutation burst is correct and immune to
  // unrelated churn (action-button hover states, etc.) inside the anchor.
  const observer = new MutationObserver(() => {
    if (openSessions.size === 0) return;
    updateSendButtonBusyState();
    for (const tracked of openSessions.values()) {
      if (tracked.completing || tracked.completed) continue;
      const anchorEl = resolveAnchorForSession(tracked);
      if (!anchorEl) continue;
      const { done, reason } = isSessionDone(tracked, anchorEl);
      if (done) void maybeCompleteSession(tracked, reason);
    }
  });
  // characterData: true — some streaming UIs update text nodes in place
  // rather than replacing elements; without this the stability debounce
  // would under-fire during real streaming and could complete prematurely.
  observer.observe(document.body, { childList: true, subtree: true, characterData: true });
}

async function initAutoAttachState() {
  const res = await sendMessage({ type: "GET_AUTO_ATTACH" });
  autoAttachEnabledCache = res?.ok ? res.enabled : true;
  renderPillLabel();
}

function init() {
  window.addEventListener("unhandledrejection", (event) => {
    console.error("[PRISM-SYNC] unhandled promise rejection:", event.reason);
  });
  window.addEventListener("error", (event) => {
    if (event.filename && event.filename.includes("claude-content.js")) {
      console.error("[PRISM-SYNC] uncaught error:", event.message, event.error);
    }
  });
  mountPrismPill();
  mountManualSyncButton();
  watchForCompletion();
  void initAutoAttachState();

  // Primary completion signal — see handleNetworkWatcherMessage above.
  window.addEventListener("message", handleNetworkWatcherMessage);

  // Send interception via capture-phase event delegation on document — this
  // survives Claude's React re-renders replacing the compose box/send
  // button DOM nodes, unlike listeners bound directly to those elements.
  document.addEventListener("keydown", handleKeydownCapture, true);
  document.addEventListener("click", handleClickCapture, true);

  // Compose box mounts asynchronously on navigation; keep trying for the pill.
  const retryPill = setInterval(mountPrismPill, 1500);
  // Safety-net poll: pure redundancy with the observer, using the same
  // isSessionDone logic, so a missed/coalesced mutation burst still gets
  // caught eventually.
  const pollHandle = setInterval(pollOpenSessions, POLL_INTERVAL_MS);
  window.addEventListener("beforeunload", () => {
    clearInterval(retryPill);
    clearInterval(pollHandle);
  });
}

if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", init);
} else {
  init();
}
