"""Unit tests for subject_grounded / distinctive_tokens."""

from __future__ import annotations

from app.intelligence.subject_grounding import (
    distinctive_tokens,
    grounding_score,
    subject_grounded,
    ungrounded_tokens,
)


def test_grounded_in_body():
    query = "How does useAiChat stream tokens?"
    symbols = [
        {
            "kind": "function",
            "chunk_kind": "function",
            "file_path": "src/hooks/use-ai-chat.ts",
            "chunk_text": "export function useAiChat() { const tokens = stream(); }",
        }
    ]
    assert "useAiChat" in distinctive_tokens(query)
    assert subject_grounded(query, symbols) is True
    assert ungrounded_tokens(query, symbols) == []


def test_import_not_body():
    query = "How does useAiChat stream tokens?"
    symbols = [
        {
            "kind": "import",
            "chunk_kind": "import",
            "file_path": "src/App.tsx",
            "chunk_text": "import { useAiChat } from './hooks/use-ai-chat'",
        }
    ]
    assert subject_grounded(query, symbols) is False
    assert "useAiChat" in ungrounded_tokens(query, symbols)


def test_file_read_import_line_is_not_body():
    query = "How does useAiChat stream tokens?"
    symbols = [
        {
            "kind": "file_read",
            "file_path": "src/App.tsx",
            "chunk_text": (
                "import { useAiChat } from './hooks/use-ai-chat'\n"
                "export function App() { return null }\n"
            ),
            "code": (
                "import { useAiChat } from './hooks/use-ai-chat'\n"
                "export function App() { return null }\n"
            ),
            "match_channels": ["read_file"],
        }
    ]
    assert subject_grounded(query, symbols) is False
    assert "useAiChat" in ungrounded_tokens(query, symbols)


def test_no_chunk_kind_falls_back_to_full_text():
    query = "How does useAiChat stream tokens?"
    symbols = [
        {
            "file_path": "src/hooks/use-ai-chat.ts",
            "chunk_text": "export function useAiChat() { return null }",
        }
    ]
    assert subject_grounded(query, symbols) is True


def test_empty_query_grounded_when_symbols_exist():
    symbols = [{"kind": "function", "chunk_text": "def foo(): pass"}]
    assert distinctive_tokens("") == []
    assert subject_grounded("", symbols) is True
    assert subject_grounded("", []) is False


def test_two_of_three_tokens_within_tolerance():
    query = "How does sendEmail map to email:send and ACTION_SCOPE_MAP?"
    tokens = distinctive_tokens(query)
    assert len(tokens) >= 3
    symbols = [
        {
            "kind": "function",
            "chunk_kind": "function",
            "file_path": "sdk/mail.py",
            "chunk_text": "def sendEmail():\n    require_scope('email:send')\n",
        }
    ]
    missing = ungrounded_tokens(query, symbols)
    assert len(missing) == 1
    assert subject_grounded(query, symbols) is True


# ── Fix 1: Per-Chunk Co-Location ─────────────────────────────────────────────


def test_chunk_local_grounding_fails_when_tokens_scattered():
    """Tokens scattered across separate chunks must NOT satisfy grounding."""
    query = "does the polling mechanism stop when sync reaches failed state"
    # Three separate chunks each containing one token — no single chunk covers all
    symbols = [
        {
            "kind": "function",
            "chunk_kind": "function",
            "file_path": "src/connectors/poller.ts",
            "chunk_text": "function startPolling() { setInterval(fetch, 5000); }",
        },
        {
            "kind": "function",
            "chunk_kind": "function",
            "file_path": "src/api/sync.ts",
            "chunk_text": "async function syncConnector() { return syncApi(); }",
        },
        {
            "kind": "function",
            "chunk_kind": "function",
            "file_path": "src/utils/status.ts",
            "chunk_text": "const FAILED = 'failed'; export function isFailed(s) { return s === FAILED; }",
        },
    ]
    # With co-location: no single chunk has all of polling+sync+failed
    # (allowed_missing=1 for 3+ tokens, so need ≥2 tokens in one chunk)
    tokens = distinctive_tokens(query)
    assert len(tokens) >= 3
    result = subject_grounded(query, symbols)
    assert result is False, "scattered tokens across unrelated chunks must not ground"


def test_chunk_local_grounding_passes_when_collocated():
    """Tokens co-located in one chunk must satisfy grounding."""
    # Use a query with a clear identifier (syncPoller) that IS in the chunk
    query = "how does syncPoller stop polling when the sync state is failed?"
    symbols = [
        {
            "kind": "function",
            "chunk_kind": "function",
            "file_path": "src/connectors/sync_poller.ts",
            "chunk_text": (
                "async function syncPoller() {\n"
                "  while (polling) {\n"
                "    const result = await sync();\n"
                "    if (result.state === 'failed') { stopPolling(); return; }\n"
                "  }\n"
                "}"
            ),
        },
    ]
    assert subject_grounded(query, symbols) is True


def test_no_kind_falls_back_to_flat_blob():
    """Symbols with no chunk_kind must still ground via flat-blob fallback."""
    query = "How does useAiChat handle streaming?"
    symbols = [
        # No kind/chunk_kind field
        {
            "file_path": "src/hooks/use-ai-chat.ts",
            "chunk_text": "export function useAiChat() { const streaming = true; }",
        }
    ]
    assert subject_grounded(query, symbols) is True


def test_ungrounded_tokens_per_chunk_diagnostic():
    """ungrounded_tokens reports tokens absent from every body chunk."""
    # Use a query with no identifiers so distinctive_tokens returns content words
    query = "does column management persist preferences across page reloads"
    symbols = [
        {
            "kind": "function",
            "chunk_kind": "function",
            "file_path": "src/hooks/useColumnManagement.ts",
            # Contains "column" and "management" but not "persist" or "preferences"
            "chunk_text": "function useColumnManagement() { return columns; }",
        }
    ]
    missing = ungrounded_tokens(query, symbols)
    missing_lower = [t.lower() for t in missing]
    # "persist" and "preferences" should NOT be in the body → reported as missing
    assert "persist" in missing_lower or "preferences" in missing_lower


# ── Fix 2: Delegation Penalty ─────────────────────────────────────────────────


def test_grounding_score_penalizes_thin_delegation():
    """A 2-line forwarding wrapper scores one less than a full implementation."""
    tokens = ["useColumnManagement"]
    thin_wrapper = {
        "kind": "function",
        "chunk_kind": "function",
        "file_path": "src/hooks/useColumnManagement.ts",
        # Only 2 non-trivial lines — thin delegation
        "chunk_text": (
            "function useColumnManagement(opts) {\n"
            "  return useColumnManagementImpl(opts);\n"
            "}"
        ),
    }
    real_impl = {
        "kind": "function",
        "chunk_kind": "function",
        "file_path": "src/hooks/useColumnManagementImpl.ts",
        "chunk_text": (
            "function useColumnManagementImpl(opts) {\n"
            "  const [cols, setCols] = useState(opts.columns);\n"
            "  const save = useCallback(() => storage.set('cols', cols), [cols]);\n"
            "  const load = useCallback(() => storage.get('cols'), []);\n"
            "  useEffect(() => { load(); }, [load]);\n"
            "  return { cols, setCols, save };\n"
            "}"
        ),
    }
    thin_score = grounding_score(thin_wrapper, tokens)
    real_score = grounding_score(real_impl, tokens)
    # Both match the token; real impl must score at least as high as the wrapper
    assert real_score >= thin_score
    # The thin wrapper must be penalised: score drops by 1
    assert thin_score == max(0, real_score - 1) or thin_score < real_score


def test_grounding_score_full_body_unpenalized():
    """A function with 10+ body lines must NOT be penalised."""
    tokens = ["processPayment"]
    hit = {
        "kind": "function",
        "chunk_kind": "function",
        "file_path": "src/payments/processor.py",
        "chunk_text": (
            "def processPayment(order):\n"
            "    validate(order)\n"
            "    charge = Charge.create(order.amount)\n"
            "    if not charge.success:\n"
            "        raise PaymentError(charge.error)\n"
            "    record = PaymentRecord(charge)\n"
            "    db.save(record)\n"
            "    notify_user(order.user, record)\n"
            "    audit_log('payment', record.id)\n"
            "    return record\n"
        ),
    }
    score = grounding_score(hit, tokens)
    # processPayment is in the blob so base=1; no penalty since body > 3 lines
    assert score == 1
