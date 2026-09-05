"""Usage extraction, pricing, and attribution for Vertex Gemini calls."""

from __future__ import annotations

import asyncio
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.infrastructure import llm_pricing
from app.config import settings
from app.infrastructure.llm_gateway import (
    LLMGateway,
    _generation_config,
    _thinking_config,
    _usage_metrics,
)
from app.observability import usage_context as uctx


class _Modality:
    def __init__(self, name: str, tokens: int) -> None:
        self.modality = SimpleNamespace(name=name)
        self.token_count = tokens


def _response(**overrides):
    """A response shaped like the Vertex payload, thinking tokens included."""
    usage = SimpleNamespace(
        prompt_token_count=7,
        candidates_token_count=2,
        total_token_count=28,
        thoughts_token_count=19,
        cached_content_token_count=0,
        tool_use_prompt_token_count=0,
        traffic_type=SimpleNamespace(name="ON_DEMAND"),
        prompt_tokens_details=[_Modality("TEXT", 7)],
        candidates_tokens_details=[_Modality("TEXT", 2)],
        cache_tokens_details=None,
        tool_use_prompt_tokens_details=None,
    )
    for key, value in overrides.items():
        setattr(usage, key, value)
    return SimpleNamespace(
        usage_metadata=usage,
        model_version="gemini-2.5-flash",
        response_id="MyucapeIFMjXgrYP2oqL-Qs",
    )


class TestUsageExtraction:
    def test_captures_every_billable_counter(self):
        metrics = _usage_metrics(_response())
        assert metrics["prompt_tokens"] == 7
        assert metrics["output_tokens"] == 2
        # The field the old gateway ignored entirely.
        assert metrics["thoughts_tokens"] == 19
        assert metrics["total_tokens"] == 28
        assert metrics["traffic_type"] == "ON_DEMAND"
        assert metrics["usage_source"] == "reported"
        assert metrics["modality_json"]["prompt"] == [{"modality": "TEXT", "tokens": 7}]

    def test_missing_usage_metadata_is_not_an_error(self):
        metrics = _usage_metrics(SimpleNamespace(usage_metadata=None))
        assert metrics["total_tokens"] == 0
        assert metrics["usage_source"] == "missing"

    def test_total_falls_back_to_the_sum_of_parts(self):
        metrics = _usage_metrics(_response(total_token_count=0))
        assert metrics["total_tokens"] == 7 + 2 + 19


class TestPricing:
    def setup_method(self):
        llm_pricing.reset_rates_cache()

    def teardown_method(self):
        llm_pricing.reset_rates_cache()

    def test_thinking_tokens_bill_at_the_output_rate(self):
        with_thoughts = llm_pricing.compute_cost_usd(
            model="gemini-2.5-flash",
            prompt_tokens=0,
            cached_prompt_tokens=0,
            output_tokens=0,
            thoughts_tokens=1_000_000,
        )
        as_output = llm_pricing.compute_cost_usd(
            model="gemini-2.5-flash",
            prompt_tokens=0,
            cached_prompt_tokens=0,
            output_tokens=1_000_000,
            thoughts_tokens=0,
        )
        assert with_thoughts == as_output == Decimal("2.500000")

    def test_cached_tokens_are_subtracted_from_the_prompt_count(self):
        # Vertex reports cached tokens *inside* promptTokenCount, and bills them
        # at 10% of the standard input rate.
        cost = llm_pricing.compute_cost_usd(
            model="gemini-2.5-flash",
            prompt_tokens=1_000_000,
            cached_prompt_tokens=1_000_000,
            output_tokens=0,
            thoughts_tokens=0,
        )
        assert cost == Decimal("0.030000")

    def test_cached_rate_is_a_tenth_of_input_across_the_table(self):
        # Google's rule for Gemini 2.5+; guards typos in the built-in table.
        # Reads _DEFAULT_RATES, not get_rates(), so a local LLM_PRICING_JSON
        # override cannot fail the invariant check.
        for name, rate in llm_pricing._DEFAULT_RATES.items():
            assert rate.cached_input == rate.input / 10, name
            if rate.cached_input_long is not None:
                assert rate.cached_input_long == rate.input_long / 10, name

    def test_provisioned_throughput_is_free_per_token(self):
        cost = llm_pricing.compute_cost_usd(
            model="gemini-2.5-flash",
            prompt_tokens=5_000_000,
            cached_prompt_tokens=0,
            output_tokens=5_000_000,
            thoughts_tokens=0,
            traffic_type="PROVISIONED_THROUGHPUT",
        )
        assert cost == Decimal("0")

    def test_longest_prefix_wins_over_a_shorter_family_match(self):
        assert llm_pricing.find_rate("gemini-2.5-flash-lite").output == Decimal("0.40")
        assert llm_pricing.find_rate("gemini-2.5-flash").output == Decimal("2.50")

    def test_publisher_path_and_version_suffix_are_stripped(self):
        assert (
            llm_pricing.normalize_model("publishers/google/models/gemini-2.5-flash@001")
            == "gemini-2.5-flash"
        )

    def test_unknown_model_yields_no_cost_rather_than_a_wrong_one(self):
        assert (
            llm_pricing.compute_cost_usd(
                model="some-unreleased-model",
                prompt_tokens=100,
                cached_prompt_tokens=0,
                output_tokens=100,
                thoughts_tokens=0,
            )
            is None
        )

    def test_flash_matches_googles_published_rate(self):
        # The only model this deployment runs.
        rate = llm_pricing.find_rate("gemini-2.5-flash")
        assert (rate.input, rate.output, rate.cached_input) == (
            Decimal("0.30"),
            Decimal("2.50"),
            Decimal("0.03"),
        )

    def test_long_context_tier_applies_above_the_threshold(self):
        short = llm_pricing.compute_cost_usd(
            model="gemini-2.5-pro",
            prompt_tokens=1_000,
            cached_prompt_tokens=0,
            output_tokens=1_000_000,
            thoughts_tokens=0,
        )
        long = llm_pricing.compute_cost_usd(
            model="gemini-2.5-pro",
            prompt_tokens=250_000,
            cached_prompt_tokens=0,
            output_tokens=1_000_000,
            thoughts_tokens=0,
        )
        assert long > short


class TestIndexModelRouting:
    """Index-time work must not silently bill at chat-model rates."""

    def test_enrich_pool_uses_the_enrich_model_for_summaries(self, monkeypatch):
        monkeypatch.setattr(settings, "llm_model", "gemini-2.5-flash", raising=False)
        monkeypatch.setattr(
            settings, "enrich_llm_model", "gemini-2.5-flash-lite", raising=False
        )
        enrich = LLMGateway(pool="enrich")
        assert enrich._index_model() == "gemini-2.5-flash-lite"

    def test_default_pool_still_uses_the_primary_model(self, monkeypatch):
        monkeypatch.setattr(settings, "llm_model", "gemini-2.5-flash", raising=False)
        monkeypatch.setattr(
            settings, "enrich_llm_model", "gemini-2.5-flash-lite", raising=False
        )
        assert LLMGateway(pool="default")._index_model() == "gemini-2.5-flash"

    def test_enrich_model_falls_back_to_the_contextual_setting(self, monkeypatch):
        monkeypatch.setattr(settings, "enrich_llm_model", None, raising=False)
        monkeypatch.setattr(
            settings, "contextual_enrichment_model", "gemini-2.5-flash-lite", raising=False
        )
        assert LLMGateway(pool="enrich")._index_model() == "gemini-2.5-flash-lite"

    def test_indexer_default_is_the_cheapest_priced_text_model(self):
        # Guards against a config change that quietly raises indexing cost.
        # Reads the declared default, not the resolved value, so a deliberate
        # local ENRICH_LLM_MODEL override cannot fail the build.
        declared = type(settings).model_fields["enrich_llm_model"].default
        configured = llm_pricing.find_rate(declared)
        cheapest = min(
            llm_pricing._DEFAULT_RATES.values(), key=lambda r: (r.input, r.output)
        )
        assert configured is not None
        assert (configured.input, configured.output) == (cheapest.input, cheapest.output)

    def test_one_shot_calls_disable_thinking(self):
        # Enrichment goes through _generation_config, which must never pay for
        # thought tokens on a "describe this chunk" prompt.
        config = _generation_config(256, 0.1, None)
        assert config.thinking_config.thinking_budget == 0


class TestUsageContext:
    def test_scope_restores_the_previous_context(self):
        uctx.clear_usage_context()
        with uctx.usage_scope(user_id="u1", operation=uctx.OP_CHAT_ANSWER):
            assert uctx.current_usage_context().user_id == "u1"
            with uctx.usage_scope(operation=uctx.OP_CHAT_TITLE):
                inner = uctx.current_usage_context()
                # Nested scopes inherit attribution and override only the label.
                assert inner.user_id == "u1"
                assert inner.operation == uctx.OP_CHAT_TITLE
            assert uctx.current_usage_context().operation == uctx.OP_CHAT_ANSWER
        assert uctx.current_usage_context() is None

    def test_caller_label_wins_over_the_gateway_default(self):
        uctx.clear_usage_context()
        with uctx.usage_scope(operation=uctx.OP_CHAT_CANVAS):
            assert uctx.resolve_operation(uctx.OP_CHAT_ANSWER) == uctx.OP_CHAT_CANVAS
        assert uctx.resolve_operation(uctx.OP_CHAT_ANSWER) == uctx.OP_CHAT_ANSWER

    def test_none_overrides_do_not_erase_existing_attribution(self):
        uctx.clear_usage_context()
        with uctx.usage_scope(user_id="u1"):
            with uctx.usage_scope(user_id=None, project_id="p1"):
                ctx = uctx.current_usage_context()
                assert ctx.user_id == "u1"
                assert ctx.project_id == "p1"


class TestThinkingConfig:
    def test_negative_budget_keeps_provider_default(self):
        assert _thinking_config(-1, include_thoughts=False) is None

    def test_zero_budget_is_an_explicit_cap(self):
        config = _thinking_config(0, include_thoughts=False)
        assert config is not None and config.thinking_budget == 0

    def test_reasoning_requests_thought_summaries(self):
        config = _thinking_config(-1, include_thoughts=True)
        assert config is not None and config.include_thoughts is True


class TestGatewayRecording:
    def _capture(self, monkeypatch) -> list[dict]:
        recorded: list[dict] = []
        monkeypatch.setattr(
            "app.infrastructure.llm_gateway.record_usage", recorded.append
        )
        return recorded

    def test_successful_call_records_cost_and_attribution(self, monkeypatch):
        recorded = self._capture(monkeypatch)
        gateway = LLMGateway(pool="default")
        uctx.clear_usage_context()
        with uctx.usage_scope(
            user_id="11111111-1111-1111-1111-111111111111",
            project_id="22222222-2222-2222-2222-222222222222",
            operation=uctx.OP_CHAT_ANSWER,
        ):
            gateway._record_usage(
                model="gemini-2.5-flash",
                call_kind="generate",
                attempt=0,
                started=0.0,
                response=_response(),
            )
        assert len(recorded) == 1
        event = recorded[0]
        assert event["operation"] == uctx.OP_CHAT_ANSWER
        assert event["user_id"] == "11111111-1111-1111-1111-111111111111"
        assert event["thoughts_tokens"] == 19
        assert event["model_version"] == "gemini-2.5-flash"
        assert event["vendor_response_id"] == "MyucapeIFMjXgrYP2oqL-Qs"
        assert event["cost_usd"] is not None
        assert event["pricing_version"] == llm_pricing.PRICING_VERSION

    def test_explicit_operation_overrides_the_scope(self, monkeypatch):
        recorded = self._capture(monkeypatch)
        gateway = LLMGateway(pool="enrich")
        uctx.clear_usage_context()
        gateway._record_usage(
            model="gemini-2.5-flash",
            call_kind="stream",
            attempt=1,
            started=0.0,
            response=_response(),
            operation=uctx.OP_ENRICH_CHUNK_CONTEXT,
        )
        assert recorded[0]["operation"] == uctx.OP_ENRICH_CHUNK_CONTEXT
        assert recorded[0]["pool"] == "enrich"
        assert recorded[0]["attempt"] == 1

    def test_failed_call_records_an_error_row(self, monkeypatch):
        recorded = self._capture(monkeypatch)
        gateway = LLMGateway(pool="default")
        gateway._record_usage(
            model="gemini-2.5-flash",
            call_kind="generate",
            attempt=2,
            started=0.0,
            status="rate_limited",
            error=RuntimeError("429 quota exceeded"),
        )
        event = recorded[0]
        assert event["status"] == "rate_limited"
        assert event["total_tokens"] == 0
        assert event["usage_source"] == "missing"
        assert "429" in event["error_message"]

    def test_recording_never_raises_into_the_call_path(self, monkeypatch):
        def _boom(_event):
            raise RuntimeError("recorder down")

        monkeypatch.setattr("app.infrastructure.llm_gateway.record_usage", _boom)
        gateway = LLMGateway(pool="default")
        gateway._record_usage(
            model="gemini-2.5-flash",
            call_kind="generate",
            attempt=0,
            started=0.0,
            response=_response(),
        )


class TestRecorderRollup:
    def test_rollup_sums_by_bucket_and_counts_errors(self):
        from app.observability.usage_recorder import UsageRecorder

        recorder = UsageRecorder()
        rows = [
            recorder._to_event_row(
                {
                    "operation": "chat.answer",
                    "model_version": "gemini-2.5-flash",
                    "traffic_type": "ON_DEMAND",
                    "prompt_tokens": 10,
                    "output_tokens": 5,
                    "thoughts_tokens": 3,
                    "total_tokens": 18,
                    "cost_usd": Decimal("0.001"),
                    "status": "ok",
                }
            ),
            recorder._to_event_row(
                {
                    "operation": "chat.answer",
                    "model_version": "gemini-2.5-flash",
                    "traffic_type": "ON_DEMAND",
                    "prompt_tokens": 20,
                    "output_tokens": 0,
                    "thoughts_tokens": 0,
                    "total_tokens": 20,
                    "status": "error",
                }
            ),
            recorder._to_event_row(
                {
                    "operation": "enrich.chunk_context",
                    "model_version": "gemini-2.5-flash",
                    "traffic_type": "ON_DEMAND",
                    "prompt_tokens": 100,
                    "total_tokens": 100,
                    "status": "ok",
                }
            ),
        ]
        buckets = recorder._rollup(rows)
        assert len(buckets) == 2
        chat = next(b for b in buckets.values() if b["operation"] == "chat.answer")
        assert chat["requests"] == 2
        assert chat["errors"] == 1
        assert chat["prompt_tokens"] == 30
        assert chat["thoughts_tokens"] == 3
        assert chat["cost_usd"] == Decimal("0.001")

    def test_record_drops_instead_of_blocking_when_full(self):
        from app.observability.usage_recorder import UsageRecorder

        async def _run():
            recorder = UsageRecorder(max_queue=2)
            for _ in range(5):
                recorder.record({"operation": "chat.answer"})
            return recorder.stats()

        stats = asyncio.run(_run())
        assert stats["queued"] == 2
        assert stats["dropped"] == 3


@pytest.mark.parametrize(
    "operation",
    [
        uctx.OP_CHAT_ANSWER,
        uctx.OP_CHAT_TOOL_LOOP,
        uctx.OP_CHAT_TITLE,
        uctx.OP_CHAT_CANVAS,
        uctx.OP_CHAT_MEMORY,
        uctx.OP_RETRIEVAL_OBLIGATIONS,
        uctx.OP_RETRIEVAL_RERANK,
        uctx.OP_RETRIEVAL_ANSWERABILITY,
        uctx.OP_ENRICH_SYMBOL_SUMMARY,
        uctx.OP_ENRICH_CHUNK_CONTEXT,
        uctx.OP_WORK_ENRICH,
        uctx.OP_WORK_LINK_RERANK,
    ],
)
def test_operation_labels_are_registered(operation):
    assert operation in uctx.KNOWN_OPERATIONS
