# Kontxt for Claude (browser extension)

Lets Claude pull project context from Kontxt and logs Q&A back automatically. Same Install → Pair flow as the ChatGPT extension; this is a separate install for claude.ai.

## End users (recommended)

1. In Kontxt, open **Connections → Claude**
2. **Step 1 — Install:** **Add to Chrome** (when listed) or **Download ZIP**
3. If using ZIP: unzip → `chrome://extensions` → Developer mode → **Load unpacked**
4. **Step 2 — Pair:** generate a code in Connections, paste it in this extension’s popup

Each extension pairs as its own device — revoke ChatGPT and Claude independently from Connections.

## Load unpacked (development)

1. Open `chrome://extensions`
2. Enable **Developer mode**
3. **Load unpacked** → select this `extension-claude/` folder
4. Pair from **Connections → Claude**

## Packaging for distribution

Same script as ChatGPT — builds both zips:

```powershell
.\scripts\package-extensions.ps1 -ApiBase "https://api.example.com" -Version "0.1.0"
```

Store URL env vars: `CLAUDE_EXTENSION_STORE_URL` / `NEXT_PUBLIC_CLAUDE_EXTENSION_STORE_URL`.

## Using it

Type in Claude’s compose box and send — context attaches automatically. Use the Kontxt pill to toggle auto-attach. Manual “Sync last answer” remains available if DOM detection misses a reply.

## Known limitation: DOM-dependent

Selectors in `content/claude-content.js` (`SELECTORS`) may need updates when Claude.ai changes markup.
