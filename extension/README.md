# Kontxt for ChatGPT (browser extension)

Lets ChatGPT pull project context from Kontxt and logs Q&A back automatically. No ChatGPT subscription, GPT Builder, or API key copy-paste required — just Install, then a one-time pairing code.

## End users (recommended)

1. In Kontxt, open **Connections → ChatGPT**
2. **Step 1 — Install:** click **Add to Chrome** (when listed) or **Download ZIP**
3. If using ZIP: unzip → `chrome://extensions` → Developer mode → **Load unpacked** → select the unzipped folder
4. **Step 2 — Pair:** generate a code in Connections, paste it in the Kontxt extension popup

## Load unpacked (development)

1. Open `chrome://extensions`
2. Enable **Developer mode**
3. **Load unpacked** → select this `extension/` folder (uses `config.js` → `http://localhost:8000`)
4. Pair from **Connections → ChatGPT** as above

## Packaging for distribution

```powershell
# From repo root — injects API_BASE and writes releases/extensions/
.\scripts\package-extensions.ps1 -ApiBase "https://api.example.com" -Version "0.1.0"
```

Docker mounts `releases/extensions` into the backend. After packaging, recreate backend so downloads appear on Connections:

```powershell
docker compose --env-file backend/.env up -d --force-recreate backend
```

Optional store listing URLs (shows **Add to Chrome** instead of emphasizing ZIP):

- Backend: `CHATGPT_EXTENSION_STORE_URL`
- Frontend: `NEXT_PUBLIC_CHATGPT_EXTENSION_STORE_URL`

## Using it

1. Type your question in ChatGPT’s compose box
2. Click the **Kontxt** pill — it inserts project context above your question
3. Send as normal; the exchange is logged back to Kontxt when the answer finishes

## Known limitation: DOM-dependent

Selectors live in `content/chatgpt-content.js` (`SELECTORS`). If the pill or auto-sync breaks after a ChatGPT UI change, update that file. The manual “Sync last answer” control is the fallback.
