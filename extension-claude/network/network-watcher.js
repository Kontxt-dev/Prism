// MAIN-world script (see manifest.json — "world": "MAIN") for claude.ai.
// Runs in the PAGE's own JS context, not the isolated content-script world,
// so it can see and wrap the page's own window.fetch calls before Claude's
// React code makes them. This is the primary completion-detection signal:
// watching the actual network stream that delivers the answer is
// unambiguous and near-instant, unlike guessing from DOM/button state.
//
// Strictly read-only / passive: clones the Response so the page's own
// consumption of the stream is completely untouched. Never modifies the
// request or response. If Claude changes its endpoint path or SSE framing,
// this simply stops firing and the content script's DOM-based fallback
// signals (button toggle, text-stability debounce, force-ceiling) take
// over — see claude-content.js.

(function () {
  // Claude's chat completion endpoint is scoped under an org id and matches
  // ".../completion" (SSE) — this pattern is intentionally broad since the
  // exact org-id segment varies per account. Verify against the live
  // Network tab if this ever stops matching — see the plan's Verification
  // section for how.
  const COMPLETION_URL_PATTERN = /\/api\/organizations\/[^/]+\/chat_conversations\/[^/]+\/completion/;

  function postStreamComplete(reason) {
    window.postMessage(
      { source: "prism-network-watcher", type: "STREAM_COMPLETE", reason, at: Date.now() },
      window.location.origin
    );
  }

  function postStreamStart() {
    window.postMessage(
      { source: "prism-network-watcher", type: "STREAM_START", at: Date.now() },
      window.location.origin
    );
  }

  async function watchStream(response) {
    if (!response.body) return;
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    try {
      // eslint-disable-next-line no-constant-condition
      while (true) {
        const { done, value } = await reader.read();
        if (done) {
          postStreamComplete("reader-done");
          return;
        }
        buffer += decoder.decode(value, { stream: true });
        // Claude's SSE framing includes a terminal event type (observed as
        // "event: message_stop" in Anthropic's own streaming API — the web
        // app's internal framing may differ slightly, verify live). Treat
        // either a message_stop event or the stream simply closing as done.
        if (buffer.includes("event: message_stop") || buffer.includes('"type":"message_stop"')) {
          postStreamComplete("message-stop-sentinel");
          return;
        }
        if (buffer.length > 8192) buffer = buffer.slice(-4096);
      }
    } catch (err) {
      // Aborted/network error — not a completion signal, just stop watching
      // silently. The content script's fallback signals cover this case.
    }
  }

  const originalFetch = window.fetch;
  window.fetch = async function (...args) {
    const request = args[0];
    const url = typeof request === "string" ? request : request?.url || "";
    const isCompletionRequest = COMPLETION_URL_PATTERN.test(url);

    if (isCompletionRequest) postStreamStart();

    const response = await originalFetch.apply(this, args);

    if (isCompletionRequest && response.ok) {
      // Clone so the page's own reader is unaffected — we only observe.
      void watchStream(response.clone());
    }

    return response;
  };

  // XHR fallback in case any code path uses XHR instead of fetch.
  const OriginalXHR = window.XMLHttpRequest;
  const originalOpen = OriginalXHR.prototype.open;
  OriginalXHR.prototype.open = function (method, url, ...rest) {
    this.__prismIsCompletion = COMPLETION_URL_PATTERN.test(url);
    if (this.__prismIsCompletion) {
      this.addEventListener("loadstart", () => postStreamStart());
      this.addEventListener("loadend", () => postStreamComplete("xhr-loadend"));
    }
    return originalOpen.call(this, method, url, ...rest);
  };
})();
