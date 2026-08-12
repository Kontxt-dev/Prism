from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from app.work.adapters.base import NormalizedWorkEntity

# Block types whose primary content lives in a `rich_text` array under a key
# matching the block's own `type` (covers the vast majority of Notion content:
# paragraphs, headings, list items, quotes, callouts, to-dos, toggles).
_RICH_TEXT_BLOCK = None  # sentinel not needed — handled generically below


def _rich_text_to_plain(rich_text: list[dict[str, Any]] | None) -> str:
    """Flatten a Notion `rich_text` array using each span's own `plain_text` —
    deliberately not re-deriving text from `.text.content`/annotations, since
    that would require reconstructing formatting rules; `plain_text` is
    exactly the already-flattened value the Notion API provides per span."""
    if not rich_text:
        return ""
    return "".join(str(span.get("plain_text") or "") for span in rich_text)


def _block_own_text(block: dict[str, Any]) -> str:
    """Extract a single block's own text — one lookup, no double-processing.
    Table rows and other structured types are handled explicitly since their
    text lives in a list-of-cells shape, not a flat `rich_text` array."""
    block_type = block.get("type")
    if not block_type:
        return ""
    payload = block.get(block_type)
    if not isinstance(payload, dict):
        return ""

    if block_type == "table_row":
        cells = payload.get("cells") or []
        return " | ".join(_rich_text_to_plain(cell) for cell in cells)

    if block_type == "code":
        code_text = _rich_text_to_plain(payload.get("rich_text"))
        language = payload.get("language") or ""
        return f"```{language}\n{code_text}\n```" if code_text else ""

    rich_text = payload.get("rich_text")
    if rich_text is not None:
        return _rich_text_to_plain(rich_text)
    return ""


def _blocks_to_text(blocks: list[dict[str, Any]] | None) -> str:
    """Recursively flatten a Notion block tree into plain text.

    Each block contributes its own text exactly once via `_block_own_text`,
    then recurses into `children` (attached by the caller when it fetches a
    block's nested children) exactly once. This is a single unambiguous pass
    per node — see the module docstring-equivalent note in
    `app/work/adapters/jira/normalizer.py::_adf_to_text` for why that
    matters: an earlier version of that function processed the same nested
    key twice, silently quadrupling stored ticket descriptions.
    """
    if not blocks:
        return ""
    lines: list[str] = []
    for block in blocks:
        if not isinstance(block, dict):
            continue
        own_text = _block_own_text(block)
        if own_text:
            lines.append(own_text)
        children = block.get("children")
        if children:
            child_text = _blocks_to_text(children)
            if child_text:
                lines.append(child_text)
    return "\n".join(lines).strip()


def _page_title(page: dict[str, Any]) -> str:
    properties = page.get("properties") or {}
    for prop in properties.values():
        if not isinstance(prop, dict) or prop.get("type") != "title":
            continue
        return _rich_text_to_plain(prop.get("title")) or "Untitled"
    return "Untitled"


class NotionNormalizer:
    def normalize_page(
        self,
        page: dict[str, Any],
        *,
        blocks: list[dict[str, Any]],
        workspace_id: str,
    ) -> NormalizedWorkEntity:
        page_id = page.get("id") or ""
        title = _page_title(page)
        body_raw = _blocks_to_text(blocks)
        last_edited = page.get("last_edited_time")
        source_updated_at: datetime | None = None
        if last_edited:
            try:
                source_updated_at = datetime.fromisoformat(
                    str(last_edited).replace("Z", "+00:00")
                )
            except ValueError:
                source_updated_at = None

        return NormalizedWorkEntity(
            entity_type="document",
            provider="notion",
            external_id=f"notion:{page_id}",
            title=title,
            body_raw=body_raw,
            status=None,
            external_url=page.get("url"),
            metadata_json={
                "page_id": page_id,
                "workspace_id": workspace_id,
                "last_edited_time": last_edited,
            },
            source_updated_at=source_updated_at or datetime.now(UTC),
        )
