"""LLM-based file summarizer using LiteLLM.

Generates per-file summaries via the configured model (default: Gemini Flash).
Uses a semaphore to limit concurrent LLM calls and a content hash cache to
avoid re-summarizing unchanged files.
"""
from __future__ import annotations

import asyncio
import pathlib
from typing import TYPE_CHECKING

from app.config import settings
from app.core.logging import get_logger

if TYPE_CHECKING:
    pass

logger = get_logger(__name__)

_PROMPT_DIR = pathlib.Path(__file__).parent / "prompts"
_SUMMARY_PROMPT = (_PROMPT_DIR / "file_summary.txt").read_text()


async def summarize_file(
    path: str,
    language: str | None,
    domain: str | None,
    symbols: list[str],
    content: bytes,
    semaphore: asyncio.Semaphore | None = None,
) -> str | None:
    """Call the LLM to summarize a single file.

    Returns the summary string, or None on failure.
    """
    if not settings.google_api_key:
        return None

    text = content.decode("utf-8", errors="ignore")
    # Truncate to save tokens — first 4000 chars covers most files
    truncated = text[:4000]

    prompt = _SUMMARY_PROMPT.format(
        path=path,
        language=language or "unknown",
        domain=domain or "general",
        symbols=", ".join(symbols[:30]) if symbols else "none",
        content=truncated,
    )

    if semaphore:
        async with semaphore:
            return await _call_llm(prompt)
    return await _call_llm(prompt)


async def _call_llm(prompt: str) -> str | None:
    try:
        import litellm

        response = await litellm.acompletion(
            model=settings.summarizer_model,
            messages=[{"role": "user", "content": prompt}],
            max_tokens=200,
            temperature=0.1,
            api_key=settings.google_api_key,
        )
        text = response.choices[0].message.content
        return text.strip() if text else None
    except Exception as e:
        logger.warning("summarizer.llm_error", error=str(e))
        return None


async def summarize_batch(
    files: list[dict],
    max_concurrent: int | None = None,
) -> dict[str, str]:
    """Summarize multiple files concurrently.

    Args:
        files: list of dicts with keys: path, language, domain, symbols, content
        max_concurrent: max concurrent LLM calls (default: settings value)

    Returns:
        dict mapping path -> summary string
    """
    max_c = max_concurrent or settings.indexer_max_concurrent_llm
    semaphore = asyncio.Semaphore(max_c)

    tasks = []
    for f in files:
        tasks.append(
            summarize_file(
                path=f["path"],
                language=f.get("language"),
                domain=f.get("domain"),
                symbols=f.get("symbols", []),
                content=f["content"],
                semaphore=semaphore,
            )
        )

    results = await asyncio.gather(*tasks, return_exceptions=True)
    summaries: dict[str, str] = {}
    for f, result in zip(files, results):
        if isinstance(result, str) and result:
            summaries[f["path"]] = result
        elif isinstance(result, Exception):
            logger.warning("summarizer.batch_error", path=f["path"], error=str(result))

    return summaries


async def build_project_profile(
    root_path: str,
    file_count: int,
    language_breakdown: dict[str, int],
    sample_paths: list[str],
) -> dict | None:
    """Generate a high-level project profile JSON via LLM."""
    if not settings.google_api_key:
        return None

    prompt_template = (_PROMPT_DIR / "project_profile.txt").read_text()
    prompt = prompt_template.format(
        root_path=root_path,
        file_count=file_count,
        language_breakdown=str(language_breakdown),
        sample_paths="\n".join(sample_paths[:50]),
    )

    try:
        import litellm, json

        response = await litellm.acompletion(
            model=settings.summarizer_model,
            messages=[{"role": "user", "content": prompt}],
            max_tokens=600,
            temperature=0.1,
            response_format={"type": "json_object"},
            api_key=settings.google_api_key,
        )
        text = response.choices[0].message.content
        if text:
            return json.loads(text.strip())
    except Exception as e:
        logger.warning("summarizer.profile_error", error=str(e))
    return None
