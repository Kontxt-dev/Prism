"""USD pricing for Vertex Gemini token usage.

Rates are USD per 1,000,000 tokens.  Cost is computed at record time and
snapshotted onto the usage row together with ``pricing_version`` so historical
figures never move when a rate is updated.

Rates were taken from Google's published Gemini pricing on 2026-09-05 and cover
the text-generation models.  They are list prices: a committed-use discount, a
non-standard region, or a negotiated rate will differ, so reconcile against your
own Vertex billing export before invoicing anyone.  Override the table without a
deploy by setting ``LLM_PRICING_JSON`` to a JSON object shaped like the
``_DEFAULT_RATES`` entries below; keys are matched against the *served*
``modelVersion`` from the response, longest prefix first.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from app.config import settings
from app.core.logging import get_logger

logger = get_logger(__name__)

# Bump whenever the rate table changes so rows stay auditable.
PRICING_VERSION = "vertex-2026-09-05"

TRAFFIC_PROVISIONED = "PROVISIONED_THROUGHPUT"

_MILLION = Decimal(1_000_000)
_QUANT = Decimal("0.000001")


@dataclass(frozen=True)
class ModelRate:
    """Per-million-token rates for one model.

    ``long_context_threshold`` switches to the ``*_long`` rates once the
    billable prompt exceeds that many tokens (the Gemini Pro models do this).
    """

    input: Decimal
    output: Decimal
    cached_input: Decimal
    long_context_threshold: int | None = None
    input_long: Decimal | None = None
    output_long: Decimal | None = None
    cached_input_long: Decimal | None = None

    def rates_for(self, prompt_tokens: int) -> tuple[Decimal, Decimal, Decimal]:
        if (
            self.long_context_threshold
            and prompt_tokens > self.long_context_threshold
            and self.input_long is not None
            and self.output_long is not None
        ):
            return (
                self.input_long,
                self.output_long,
                self.cached_input_long or self.cached_input,
            )
        return self.input, self.output, self.cached_input


def _d(value: Any) -> Decimal:
    return Decimal(str(value))


# Text-generation Gemini models, USD per 1M tokens, verified against
# https://ai.google.dev/gemini-api/docs/pricing on 2026-09-05.  Vertex charges
# the same list rates for these models and applies the same "cached input is
# 10% of standard input" rule.
#
# Two known limits of this table, neither of which Prism hits today:
#   * Rates are the TEXT rates. Audio input is billed higher on several models
#     (2.5 Flash: $1.00 in / $0.10 cached). The gateway only ever sends text,
#     and per-modality counts are still stored in `modality_json` if that
#     changes.
#   * Explicit context caching also carries an hourly *storage* charge
#     ($1.00 per 1M tokens/hour on 2.5 Flash) that no per-call record can
#     capture. Prism does not create caches, so cached tokens read 0.
_DEFAULT_RATES: dict[str, ModelRate] = {
    # -- Gemini 2.5 (gemini-2.5-flash is what this deployment runs) --------
    "gemini-2.5-flash-lite": ModelRate(
        input=_d("0.10"), output=_d("0.40"), cached_input=_d("0.01")
    ),
    "gemini-2.5-flash": ModelRate(
        input=_d("0.30"), output=_d("2.50"), cached_input=_d("0.03")
    ),
    "gemini-2.5-pro": ModelRate(
        input=_d("1.25"),
        output=_d("10.00"),
        cached_input=_d("0.125"),
        long_context_threshold=200_000,
        input_long=_d("2.50"),
        output_long=_d("15.00"),
        cached_input_long=_d("0.25"),
    ),
    # -- Gemini 3.x, so an upgrade does not silently lose its cost ---------
    "gemini-3-flash": ModelRate(
        input=_d("0.50"), output=_d("3.00"), cached_input=_d("0.05")
    ),
    "gemini-3.1-flash-lite": ModelRate(
        input=_d("0.25"), output=_d("1.50"), cached_input=_d("0.025")
    ),
    "gemini-3.1-pro": ModelRate(
        input=_d("2.00"),
        output=_d("12.00"),
        cached_input=_d("0.20"),
        long_context_threshold=200_000,
        input_long=_d("4.00"),
        output_long=_d("18.00"),
        cached_input_long=_d("0.40"),
    ),
    "gemini-3.5-flash-lite": ModelRate(
        input=_d("0.30"), output=_d("2.50"), cached_input=_d("0.03")
    ),
    "gemini-3.5-flash": ModelRate(
        input=_d("1.50"), output=_d("9.00"), cached_input=_d("0.15")
    ),
    # Promotional rates that DOUBLE on 2027-01-01 ($1.50 / $7.50 / $0.15).
    # Update this table and bump PRICING_VERSION before then, or these three
    # will under-report by half.
    "gemini-3.6-flash": ModelRate(
        input=_d("0.75"), output=_d("3.75"), cached_input=_d("0.075")
    ),
    "gemini-3.7-flash": ModelRate(
        input=_d("0.75"), output=_d("3.75"), cached_input=_d("0.075")
    ),
    "gemini-3.8-flash": ModelRate(
        input=_d("0.75"), output=_d("3.75"), cached_input=_d("0.075")
    ),
}

_UNKNOWN_MODELS: set[str] = set()
_rates_cache: dict[str, ModelRate] | None = None


def _parse_override(raw: str) -> dict[str, ModelRate]:
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError("LLM_PRICING_JSON must be a JSON object")
    out: dict[str, ModelRate] = {}
    for name, row in data.items():
        if not isinstance(row, dict):
            continue
        out[str(name).strip().lower()] = ModelRate(
            input=_d(row.get("input", 0)),
            output=_d(row.get("output", 0)),
            cached_input=_d(row.get("cached_input", row.get("input", 0))),
            long_context_threshold=(
                int(row["long_context_threshold"])
                if row.get("long_context_threshold")
                else None
            ),
            input_long=_d(row["input_long"]) if row.get("input_long") else None,
            output_long=_d(row["output_long"]) if row.get("output_long") else None,
            cached_input_long=(
                _d(row["cached_input_long"]) if row.get("cached_input_long") else None
            ),
        )
    return out


def get_rates() -> dict[str, ModelRate]:
    global _rates_cache
    if _rates_cache is not None:
        return _rates_cache
    rates = dict(_DEFAULT_RATES)
    raw = (getattr(settings, "llm_pricing_json", None) or "").strip()
    if raw:
        try:
            rates.update(_parse_override(raw))
            logger.info("llm.pricing.override_loaded", models=len(rates))
        except Exception as exc:
            logger.error("llm.pricing.override_invalid", error=str(exc))
    _rates_cache = rates
    return rates


def reset_rates_cache() -> None:
    """Test hook — re-reads ``LLM_PRICING_JSON`` on the next lookup."""
    global _rates_cache
    _rates_cache = None
    _UNKNOWN_MODELS.clear()


def normalize_model(model: str | None) -> str:
    """Strip the Vertex publisher path and version suffix from a model id."""
    name = (model or "").strip().lower()
    if not name:
        return ""
    if "/" in name:
        name = name.rsplit("/", 1)[-1]
    if "@" in name:
        name = name.split("@", 1)[0]
    return name


def find_rate(model: str | None) -> ModelRate | None:
    name = normalize_model(model)
    if not name:
        return None
    rates = get_rates()
    exact = rates.get(name)
    if exact is not None:
        return exact
    # Longest prefix wins so "gemini-2.5-flash-lite" never matches the
    # "gemini-2.5-flash" entry first.
    for key in sorted(rates, key=len, reverse=True):
        if name.startswith(key):
            return rates[key]
    if name not in _UNKNOWN_MODELS:
        _UNKNOWN_MODELS.add(name)
        logger.warning("llm.pricing.unknown_model", model=name)
    return None


def compute_cost_usd(
    *,
    model: str | None,
    prompt_tokens: int,
    cached_prompt_tokens: int,
    output_tokens: int,
    thoughts_tokens: int,
    tool_prompt_tokens: int = 0,
    traffic_type: str | None = None,
) -> Decimal | None:
    """Cost for one call, or ``None`` when the model has no known rate.

    Three rules that are easy to get wrong:

    * ``promptTokenCount`` from Vertex *includes* cached tokens, so the cached
      count is subtracted before charging the full input rate.
    * ``thoughtsTokenCount`` is billed at the **output** rate.
    * Provisioned-throughput traffic is pre-paid — tokens still count, cost is 0.
    """
    if (traffic_type or "").upper() == TRAFFIC_PROVISIONED:
        return Decimal("0")

    rate = find_rate(model)
    if rate is None:
        return None

    billable_prompt = max(0, int(prompt_tokens) - int(cached_prompt_tokens))
    cached = max(0, int(cached_prompt_tokens))
    tool_prompt = max(0, int(tool_prompt_tokens))
    billable_output = max(0, int(output_tokens)) + max(0, int(thoughts_tokens))

    input_rate, output_rate, cached_rate = rate.rates_for(int(prompt_tokens))
    total = (
        (Decimal(billable_prompt + tool_prompt) * input_rate)
        + (Decimal(cached) * cached_rate)
        + (Decimal(billable_output) * output_rate)
    ) / _MILLION
    return total.quantize(_QUANT, rounding=ROUND_HALF_UP)
