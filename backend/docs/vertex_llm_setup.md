# LLM provider: Vertex AI (Gemini)

Prism's backend calls Google Vertex AI for every LLM use case (chat, retrieval judge, contextual enrichment) through Google's official `google-genai` SDK — `llm_gateway.py` no longer hand-rolls the REST request/response shapes.

## Auth: service-account credentials

`llm_gateway.py` builds one shared `genai.Client(vertexai=True, credentials=..., project=..., location=...)`, where `credentials` comes from a downloaded service-account JSON key file via `google.oauth2.service_account.Credentials.from_service_account_file(...)`.

This project's key belongs to `sshogunn-1@product-507203.iam.gserviceaccount.com`. The key file is never committed — it's gitignored (`credentials/`) and mounted into the backend container at `/app/credentials/` via `docker-compose.yml`.

We previously used a service-account-*bound API key* (`x-goog-api-key` header, no project/location needed — Vertex "Express mode"). That stopped being viable once we moved off the hand-rolled REST client: `google-genai` (as of 2.22.0) sends that key type in a way Vertex rejects (`401 ACCESS_TOKEN_TYPE_UNSUPPORTED`), confirmed live before switching. Full service-account credentials are the SDK's natively-supported auth path.

## Config (`backend/.env`)

```
LLM_SERVICE_ACCOUNT_FILE=/app/credentials/<your-key>.json
LLM_GCP_PROJECT=product-507203
LLM_GCP_LOCATION=us-central1
LLM_MODEL=gemini-2.5-flash

RETRIEVAL_LLM_MODEL=gemini-2.5-flash
CONTEXTUAL_ENRICHMENT_MODEL=gemini-2.5-flash
```

`RETRIEVAL_LLM_MODEL` and `CONTEXTUAL_ENRICHMENT_MODEL` can point at a different model string, but always authenticate through the same shared client/credentials — there's no more per-call API key to isolate quota with; the client-side semaphore/RPM limiter (`LLM_MAX_CONCURRENT`/`LLM_MAX_RPM`) is the only throttle now.

Every model string in config must be a bare Vertex publisher model id (`gemini-2.5-flash`), not an OpenRouter/OpenAI-style id.

## Model options on Vertex (`publishers/google/models/*`)

| Model | Use for | Notes |
|---|---|---|
| `gemini-2.5-flash` | Default for everything right now | Fast, cheap, good default for judge/rerank/enrichment/chat |
| `gemini-2.5-flash-lite` | High-volume, latency-sensitive calls (e.g. per-chunk enrichment at scale) | Cheaper/faster than flash, lower quality ceiling |
| `gemini-2.5-pro` | Final chat answers only, if flash's quality falls short | Slower and more expensive — don't use for the judge/rerank/obligations loop |

## Gemini 2.5's hidden "thinking" tokens

Gemini 2.5 models spend part of `maxOutputTokens` on an invisible internal reasoning pass before producing visible output — enabled by default. With a small token budget (the judge, rerank, and summary calls all use budgets under ~600 tokens), this silently starved the visible output and produced truncated or hallucinated JSON.

Fixed by setting `thinking_config=ThinkingConfig(thinking_budget=0)` on every call that goes through `_call_llm` (i.e. `complete`, `summarize_symbol`, `summarize_symbols_batch`, `plan_obligations`, `listwise_rerank`, `judge_answerability`, `generate_chunk_contexts_batch`). `stream_chat` and `chat_with_tools` (the user-facing chat path) were left with thinking enabled — they use much larger budgets (8192 / 1024 tokens) where the reasoning pass doesn't starve the answer, and can instead be surfaced to the user as thought-summary text (`emit_reasoning`/`include_reasoning`).

## What the SDK replaced

All of the translation that used to live in `llm_gateway.py` — building `contents`/`parts` dicts, `functionDeclarations`, SSE line parsing, three separately hand-rolled retry loops — is now handled by `google.genai.types` (`Content`, `Part`, `FunctionDeclaration`, `Tool`, `GenerateContentConfig`) and `client.aio.models.generate_content` / `generate_content_stream`. Every other caller (`chat_service.py`, `intelligence/services.py`, etc.) is unchanged — they still call `gateway.complete()`, `gateway.stream_chat()`, `gateway.chat_with_tools()` and get back the same shapes as before.

The free-tier daily-quota circuit breaker (`LlmQuotaExhaustedError` / `provider_quota_exhausted()`) was removed when we moved to paid billing — it only ever guarded against a free-tier daily cap, which doesn't apply anymore. The per-project requests-per-minute/concurrency throttle (`LLM_MAX_RPM`/`LLM_MAX_CONCURRENT`) stays — that's a real Vertex quota that exists on paid tier too, just at higher limits.
