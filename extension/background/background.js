// Background service worker — the only part of this extension that talks to
// Prism's backend. MV3 service workers aren't subject to page-context CORS,
// so this avoids needing chrome-extension:// added to the server's allowlist.

const API_BASE = "http://localhost:8000"; // dev default — swap for a real deployed URL in production builds

async function getDeviceToken() {
  const { deviceToken } = await chrome.storage.local.get("deviceToken");
  return deviceToken || null;
}

async function claimCode(code) {
  const res = await fetch(`${API_BASE}/api/v1/extension/pair/claim`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      code,
      browser: "chrome",
      extension_version: chrome.runtime.getManifest().version,
    }),
  });
  if (!res.ok) {
    const body = await res.text();
    throw new Error(body || `HTTP ${res.status}`);
  }
  const data = await res.json();
  await chrome.storage.local.set({
    deviceToken: data.device_token,
    deviceName: data.name,
  });
  return data;
}

async function fetchContext(body) {
  const token = await getDeviceToken();
  if (!token) throw new Error("not_paired");
  const res = await fetch(`${API_BASE}/api/v1/extension/context`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${token}`,
    },
    body: JSON.stringify(body),
  });
  if (!res.ok) {
    const errBody = await res.text();
    throw new Error(errBody || `HTTP ${res.status}`);
  }
  return res.json();
}

async function completeSession(sessionId, summary) {
  const token = await getDeviceToken();
  if (!token) throw new Error("not_paired");
  const res = await fetch(`${API_BASE}/api/v1/extension/sessions/${sessionId}/complete`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${token}`,
    },
    body: JSON.stringify({ response_summary: summary }),
  });
  return res.ok;
}

chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
  (async () => {
    try {
      switch (msg.type) {
        case "CLAIM_CODE": {
          const data = await claimCode(msg.code);
          sendResponse({ ok: true, data });
          break;
        }
        case "GET_PAIR_STATUS": {
          const token = await getDeviceToken();
          const { deviceName } = await chrome.storage.local.get("deviceName");
          sendResponse({ ok: true, paired: !!token, deviceName: deviceName || null });
          break;
        }
        case "UNPAIR": {
          await chrome.storage.local.remove(["deviceToken", "deviceName"]);
          sendResponse({ ok: true });
          break;
        }
        case "FETCH_CONTEXT": {
          const data = await fetchContext(msg.body);
          sendResponse({ ok: true, data });
          break;
        }
        case "COMPLETE_SESSION": {
          const ok = await completeSession(msg.sessionId, msg.summary);
          sendResponse({ ok });
          break;
        }
        default:
          sendResponse({ ok: false, error: "unknown_message_type" });
      }
    } catch (err) {
      sendResponse({ ok: false, error: err instanceof Error ? err.message : String(err) });
    }
  })();
  return true; // keep the message channel open for the async response
});
