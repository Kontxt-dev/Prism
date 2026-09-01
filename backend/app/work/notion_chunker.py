"""Section-aware chunking for Notion pages."""

from __future__ import annotations

from typing import Any


def chunk_by_sections_flat(blocks: list[dict[str, Any]]) -> str:
    """Flatten all Notion blocks to a single string, preserving heading structure.

    Used to build the full-document text passed to voyage-context-4
    contextualized_embed().  The model receives the complete page in one
    call; heading markers are kept so the model understands document structure.

    Returns:
        Single string with heading markers (## / ### …) followed by block text.
    """
    if not blocks:
        return ""

    parts: list[str] = []
    for block in blocks:
        if not isinstance(block, dict):
            continue
        block_type = block.get("type") or ""
        if block_type == "heading_1":
            payload = block.get("heading_1", {})
            heading_text = _extract_rich_text(payload.get("rich_text", []))
            if heading_text:
                parts.append(f"# {heading_text}")
        elif block_type == "heading_2":
            payload = block.get("heading_2", {})
            heading_text = _extract_rich_text(payload.get("rich_text", []))
            if heading_text:
                parts.append(f"## {heading_text}")
        elif block_type == "heading_3":
            payload = block.get("heading_3", {})
            heading_text = _extract_rich_text(payload.get("rich_text", []))
            if heading_text:
                parts.append(f"### {heading_text}")
        else:
            text = _extract_block_text(block)
            if text:
                parts.append(text)

    return "\n".join(parts)


def chunk_by_sections(blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Chunk Notion blocks by section (headings).
    
    Args:
        blocks: List of Notion block objects
        
    Returns:
        List of chunks, each with:
        - section_title: Title of the section
        - text: Combined text of the section
        - start_block_id: ID of the first block in the section
        - block_count: Number of blocks in the section
    """
    if not blocks:
        return []
    
    chunks: list[dict[str, Any]] = []
    current_section: dict[str, Any] | None = None
    current_text_parts: list[str] = []
    
    for block in blocks:
        if not isinstance(block, dict):
            continue
        
        block_type = block.get("type")
        block_id = block.get("id", "")
        
        # Check if this is a heading block
        is_heading = block_type in ("heading_1", "heading_2", "heading_3")
        
        if is_heading:
            # Save previous section if exists
            if current_section is not None:
                current_section["text"] = "\n".join(current_text_parts).strip()
                current_section["block_count"] = len(current_text_parts)
                if current_section["text"]:  # Only add non-empty sections
                    chunks.append(current_section)
            
            # Start new section
            heading_payload = block.get(block_type, {})
            heading_text = _extract_rich_text(heading_payload.get("rich_text", []))
            
            current_section = {
                "section_title": heading_text or "Untitled Section",
                "start_block_id": block_id,
                "level": int(block_type.split("_")[1]),  # heading_1 -> 1
            }
            current_text_parts = []
        else:
            # Add block text to current section
            text = _extract_block_text(block)
            if text:
                current_text_parts.append(text)
                
                # Split section if it exceeds max length
                if len("\n".join(current_text_parts)) > 1500:
                    if current_section is not None:
                        current_section["text"] = "\n".join(current_text_parts[:-1]).strip()
                        current_section["block_count"] = len(current_text_parts) - 1
                        if current_section["text"]:
                            chunks.append(current_section)
                        
                        # Start new subsection
                        current_section = {
                            "section_title": current_section["section_title"] + " (continued)",
                            "start_block_id": block_id,
                            "level": current_section.get("level", 2),
                        }
                        current_text_parts = [text]
    
    # Save final section
    if current_section is not None and current_text_parts:
        current_section["text"] = "\n".join(current_text_parts).strip()
        current_section["block_count"] = len(current_text_parts)
        if current_section["text"]:
            chunks.append(current_section)
    
    return chunks


def _extract_rich_text(rich_text: list[dict[str, Any]]) -> str:
    """Extract plain text from Notion rich_text array."""
    if not rich_text:
        return ""
    return "".join(str(span.get("plain_text") or "") for span in rich_text)


def _extract_block_text(block: dict[str, Any]) -> str:
    """Extract text from a single Notion block."""
    block_type = block.get("type")
    if not block_type:
        return ""
    
    payload = block.get(block_type)
    if not isinstance(payload, dict):
        return ""
    
    # Handle different block types
    if block_type == "table_row":
        cells = payload.get("cells", [])
        return " | ".join(_extract_rich_text(cell) for cell in cells)
    
    if block_type == "code":
        code_text = _extract_rich_text(payload.get("rich_text", []))
        language = payload.get("language", "")
        return f"```{language}\n{code_text}\n```" if code_text else ""
    
    # Most blocks have rich_text
    rich_text = payload.get("rich_text")
    if rich_text is not None:
        return _extract_rich_text(rich_text)
    
    return ""
