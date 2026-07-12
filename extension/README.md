# Prism for ChatGPT (browser extension)

Lets ChatGPT pull project context from Prism and logs Q&A back automatically. No ChatGPT subscription, GPT Builder, or API key copy-paste required — just a one-time pairing code.

## Load it (development)

1. Open `chrome://extensions`
2. Enable **Developer mode** (top right)
3. Click **Load unpacked**, select this `extension/` folder
4. The Prism icon appears in your toolbar

## Pair it

1. In Prism, go to **Connections** → click **Connect ChatGPT** → copy the code shown
2. Click the Prism extension icon → paste the code → **Connect**
3. Open chatgpt.com — a small "Prism" pill appears near the bottom right

## Using it

1. Type your question in ChatGPT's compose box
2. Click the **Prism** pill — it fetches relevant code context from your connected project and inserts it above your question
3. Send the message as normal
4. Once ChatGPT finishes answering, the extension automatically logs the exchange back to Prism (check **Connections → ChatGPT** in Prism, or the small "Sync last answer to Prism" button if auto-detection ever misses it)

## Important: `API_BASE` is hardcoded for local dev

`background/background.js` points at `http://localhost:8000` by default. **Before distributing this to real users, change `API_BASE` to your deployed backend's public URL** — a local extension install can reach `localhost` on the same machine, but nobody else's browser can.

## Known limitation: DOM-dependent

The content script (`content/chatgpt-content.js`) detects ChatGPT's compose box and response-completion by watching specific page elements. OpenAI has changed this markup before and may again — if the Prism pill stops appearing or auto-sync stops firing, check `SELECTORS` at the top of `chatgpt-content.js` first; it's the single place all selectors live, by design, so a fix is a one-file change. The manual "Sync last answer to Prism" button is a deliberate fallback that keeps working even if the automatic detection breaks.

## Chrome Web Store

Not published yet — this ships via "Load unpacked" for now (see Phase 2 in the project plan for store submission).
