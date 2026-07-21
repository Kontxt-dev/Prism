// MAIN-world script (see manifest.json — "world": "MAIN") for chatgpt.com.
// Runs in the PAGE's own JS context, not the isolated content-script world,
// so it can see and wrap the page's own window.fetch calls before ChatGPT's
// React code makes them. This is the primary completion-detection signal:
// watching the actual network stream that delivers the answer is
// unambiguous and near-instant, unlike guessing from DOM/button state.
//
// Strictly read-only / passive: clones the Response so the page's own
// consumption of the stream is completely untouched. Never modifies the
// request or response. If ChatGPT changes its endpoint path or SSE framing,
// this simply stops firing and the content script's DOM-based fallback
// signals (button toggle, text-stability debounce, force-ceiling) take
// over — see chatgpt-content.js.

(function () {
  // Known public endpoint for ChatGPT's conversation streaming API. Verify
  // against the live Network tab if this ever stops matching — see the
  // plan's Verification section for how.
  const CONVERSATION_URL_PATTERN = /\/backend-api\/(f\/)?conversation(\?|$)/;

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
        // OpenAI's SSE framing sends a terminal "data: [DONE]" line — treat
        // it as completion even if the underlying stream stays open a beat
        // longer than that (observed behavior on some ChatGPT builds).
        if (buffer.includes("data: [DONE]")) {
          postStreamComplete("done-sentinel");
          return;
        }
        // Cap buffer growth — we only need to see the tail for the
        // sentinel, not retain the whole transcript.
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
    const isConversationRequest = CONVERSATION_URL_PATTERN.test(url);

    if (isConversationRequest) postStreamStart();

    const response = await originalFetch.apply(this, args);

    if (isConversationRequest && response.ok) {
      // Clone so the page's own reader is unaffected — we only observe.
      void watchStream(response.clone());
    }

    return response;
  };

  // XHR fallback: some ChatGPT code paths historically used XHR instead of
  // fetch for the same endpoint. Watch readyState transitions as a coarser
  // (non-streaming-aware, but still near-instant) completion signal.
  const OriginalXHR = window.XMLHttpRequest;
  const originalOpen = OriginalXHR.prototype.open;
  OriginalXHR.prototype.open = function (method, url, ...rest) {
    this.__prismIsConversation = CONVERSATION_URL_PATTERN.test(url);
    if (this.__prismIsConversation) {
      this.addEventListener("loadstart", () => postStreamStart());
      this.addEventListener("loadend", () => postStreamComplete("xhr-loadend"));
    }
    return originalOpen.call(this, method, url, ...rest);
  };
})();
