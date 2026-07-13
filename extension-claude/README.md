# Prism for Claude (browser extension)

Lets Claude pull project context from Prism and logs Q&A back automatically. Same pairing/auth mechanism as the ChatGPT extension — this is a separate, independent extension install for claude.ai.

## Load it (development)

1. Open `chrome://extensions`
2. Enable **Developer mode** (top right)
3. Click **Load unpacked**, select this `extension-claude/` folder
4. The Prism icon appears in your toolbar (you can pin it separately from the ChatGPT extension's icon)

## Pair it

Same flow as the ChatGPT extension — get a pairing code from Prism's Connections page, enter it in this extension's popup. Each extension gets its own paired device, so you can revoke one independently of the other from Prism's Connections page.

## Using it

Just type your question in Claude's compose box and hit Enter/Send — context attaches automatically. Click the Prism pill (bottom-right of the page) to toggle auto-attach on/off.

## Known limitation: DOM-dependent, lower confidence than the ChatGPT version

The compose-box, send-button, and especially the response-completion selectors in `content/claude-content.js` are best-effort guesses at Claude.ai's current DOM structure — they haven't been verified against the live site the way the ChatGPT selectors were (iterated live during testing). If the Prism pill doesn't appear, or auto-sync-back never fires, check `SELECTORS` at the top of `claude-content.js` first — inspect the actual compose box / send button / completed message in Chrome DevTools and update the selectors there. The manual "Sync last answer to Prism" button is a deliberate fallback that should keep working even if auto-detection is off.

## Important: `API_BASE` is hardcoded for local dev

Same as the ChatGPT extension — `background/background.js` points at `http://localhost:8000` by default. Change this before distributing to real users.
