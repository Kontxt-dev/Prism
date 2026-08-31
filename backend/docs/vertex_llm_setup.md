# LLM provider: Vertex AI (Gemini)

Prism's backend calls Google Vertex AI directly for every LLM use case (chat, retrieval judge, contextual enrichment). There is no OpenAI-compatible layer in between — `llm_gateway.py` speaks Vertex's native `generateContent`/`streamGenerateContent` request and response shape.

## Auth: service-account-bound API key

Requests authenticate with a static API key bound to a service account, sent as:

```
x-goog-api-key: <key>
```

not `Authorization: Bearer`. This key type is created from Google Cloud Console → Credentials → Create Credentials → API key, selecting the **Agent Platform API** restriction, which triggers a service-account picker (the key must be bound to one — plain unbound API keys are rejected by Vertex with `API_KEY_SERVICE_BLOCKED` / `ACCESS_TOKEN_TYPE_UNSUPPORTED`).

This project's key is bound to `prism-vertex@product-507203.iam.gserviceaccount.com` (role `roles/aiplatform.user`).

Two org policies had to be relaxed on `product-507203` to allow this:
- `iam.managed.disableServiceAccountKeyCreation` — irrelevant in the end (we didn't end up using downloadable JSON keys)
- `iam.managed.disableServiceAccountApiKeyCreation` — this is the one that actually gated service-account-bound API key creation; already `enforce: false` on this project

## Config (`backend/.env`)

```
LLM_API_BASE_URL=https://aiplatform.googleapis.com/v1/publishers/google/models
LLM_API_KEY=<service-account-bound key>
LLM_MODEL=gemini-2.5-flash

RETRIEVAL_LLM_API_KEY=<same key, or a separate one to isolate quota>
RETRIEVAL_LLM_MODEL=gemini-2.5-flash

CONTEXTUAL_ENRICHMENT_MODEL=gemini-2.5-flash
```

`LLM_API_BASE_URL` is the **base** path only — no model or method suffix. The gateway builds the full URL per call:

```
{LLM_API_BASE_URL}/{model}:generateContent          (one-shot / batch)
{LLM_API_BASE_URL}/{model}:streamGenerateContent?alt=sse   (streaming chat)
```

Every model string in config (`LLM_MODEL`, `RETRIEVAL_LLM_MODEL`, `CONTEXTUAL_ENRICHMENT_MODEL`) must be a bare Vertex publisher model id (`gemini-2.5-flash`, not `openai/gpt-4o-mini` or `openrouter/...` — those were leftovers from the old OpenRouter setup and will 404 against this URL scheme).

## Model options on Vertex (`publishers/google/models/*`)

| Model | Use for | Notes |
|---|---|---|
| `gemini-2.5-flash` | Default for everything right now | Fast, cheap, good default for judge/rerank/enrichment/chat |
| `gemini-2.5-flash-lite` | High-volume, latency-sensitive calls (e.g. per-chunk enrichment at scale) | Cheaper/faster than flash, lower quality ceiling |
| `gemini-2.5-pro` | Final chat answers only, if flash's quality falls short | Slower and more expensive — don't use for the judge/rerank/obligations loop |

All three support the same request shape (`contents`/`parts`, `generationConfig`, `tools`) used by this gateway, so switching any of the three config model vars is a one-line env change, no code change.

## Gemini 2.5's hidden "thinking" tokens

Gemini 2.5 models spend part of `generationConfig.maxOutputTokens` on an invisible internal reasoning pass before producing visible output (`usageMetadata.thoughtsTokenCount` in the raw response) — enabled by default. With a small token budget (the judge, rerank, and summary calls all use budgets under ~600 tokens), this silently starved the visible output and produced truncated or hallucinated JSON.

Fixed by setting `generationConfig.thinkingConfig.thinkingBudget = 0` on every call that goes through `_call_llm` (i.e. `complete`, `summarize_symbol`, `summarize_symbols_batch`, `plan_obligations`, `listwise_rerank`, `judge_answerability`, `generate_chunk_contexts_batch`). `stream_chat` and `chat_with_tools` (the user-facing chat path) were left with thinking enabled — they use much larger budgets (8192 / 1024 tokens) where the reasoning pass doesn't starve the answer, and it may improve answer quality for tool-use decisions.

## Request/response shape differences from the old OpenRouter/OpenAI setup

| | OpenAI-style (old) | Vertex (current) |
|---|---|---|
| Auth header | `Authorization: Bearer <key>` | `x-goog-api-key: <key>` |
| Messages | `messages: [{role, content}]` | `contents: [{role, parts: [{text}]}]` (system messages move to `systemInstruction`) |
| Assistant role name | `assistant` | `model` |
| Tool result role | `tool` (`tool_call_id`) | `function` (`functionResponse`, matched back to the call by name) |
| Tool schema | `{"type":"function","function":{name,description,parameters}}` | `{"functionDeclarations":[{name,description,parameters}]}` |
| Forcing a tool call | `tool_choice: {"type":"function","function":{"name":...}}` | `toolConfig: {"functionCallingConfig":{"mode":"ANY","allowedFunctionNames":[...]}}` |
| JSON mode | `response_format: {"type":"json_object"}` | `generationConfig.responseMimeType: "application/json"` |
| Response text | `choices[0].message.content` | `candidates[0].content.parts[].text` (joined) |
| Finish reason | `"stop"`, `"length"`, ... | `"STOP"`, `"MAX_TOKENS"`, ... — mapped back to the lowercase OpenAI-style strings in `_map_finish_reason` so existing callers (e.g. truncation retry logic checking `finish_reason == "length"`) didn't need to change |
| Streaming | `data: {...}` SSE, ends with `data: [DONE]` | `data: {...}` SSE (via `?alt=sse`), no `[DONE]` sentinel — stream just closes |

All of this translation lives inside `backend/app/infrastructure/llm_gateway.py`; every other caller (`chat_service.py`, `intelligence/services.py`, etc.) is unchanged — they still call `gateway.complete()`, `gateway.stream_chat()`, `gateway.chat_with_tools()` and get back the same shapes as before.
