"""Format work snapshots for LLM tool results."""

from __future__ import annotations

from typing import Any


def format_work_snapshot(snapshot: dict[str, Any], mode: str = "compact") -> str:
    """Format a work recall snapshot as markdown for LLM consumption.
    
    Args:
        snapshot: Work recall snapshot dict
        mode: "compact" for inline citation, "full" for detailed inspection
        
    Returns:
        Formatted markdown string
    """
    if not snapshot:
        return "No work item found."
    
    work_key = snapshot.get("work_key", "unknown")
    title = snapshot.get("title", "Untitled")
    status = snapshot.get("status")
    provider = snapshot.get("provider", "unknown")
    url = snapshot.get("url", "")
    body = snapshot.get("body_raw", "")
    
    # Requirements/decisions from enrichment
    requirements = snapshot.get("requirements", [])
    decisions = snapshot.get("technical_decisions", [])
    
    # Code targets from linker
    code_targets = snapshot.get("code_targets", [])
    related_docs = snapshot.get("related_docs", [])
    
    # Build output
    if mode == "compact":
        parts = [f"**{work_key}** [{provider}]: {title}"]
        if status:
            parts.append(f"(Status: {status})")
        if url:
            parts.append(f"\nLink: {url}")
        if requirements:
            parts.append(f"\n\nRequirements ({len(requirements)}):")
            for req in requirements[:3]:
                parts.append(f"- {req}")
            if len(requirements) > 3:
                parts.append(f"... and {len(requirements) - 3} more")
        if code_targets:
            parts.append(f"\n\nLinked code files ({len(code_targets)}):")
            for target in code_targets[:5]:
                parts.append(f"- {target.get('file_path', 'unknown')}")
            if len(code_targets) > 5:
                parts.append(f"... and {len(code_targets) - 5} more")
        if related_docs:
            parts.append(f"\n\nRelated documents ({len(related_docs)}):")
            for doc in related_docs[:3]:
                key_prefix = f"{doc['work_key']} " if doc.get("work_key") else ""
                parts.append(f"- {key_prefix}[{doc.get('provider')}]: {doc.get('title')}")
        return "\n".join(parts)
    
    # Full mode for inspect_context
    parts = [f"# {work_key}: {title}\n"]
    parts.append(f"**Provider**: {provider}")
    if status:
        parts.append(f"**Status**: {status}")
    if url:
        parts.append(f"**URL**: {url}")
    parts.append("\n## Description\n")
    if body:
        parts.append(body[:1500])
        if len(body) > 1500:
            parts.append("\n... (truncated)")
    else:
        parts.append("(No description)")
    
    if requirements:
        parts.append("\n\n## Requirements\n")
        for i, req in enumerate(requirements, 1):
            parts.append(f"{i}. {req}")
    
    if decisions:
        parts.append("\n\n## Technical Decisions\n")
        for i, dec in enumerate(decisions, 1):
            parts.append(f"{i}. {dec}")

    if related_docs:
        parts.append("\n\n## Related Documents\n")
        for doc in related_docs:
            key_prefix = f"{doc['work_key']} " if doc.get("work_key") else ""
            parts.append(f"- {key_prefix}[{doc.get('provider')}]: {doc.get('title')}")

    if code_targets:
        parts.append(f"\n\n## Linked Code ({len(code_targets)} files)\n")
        for target in code_targets[:15]:
            fp = target.get("file_path", "unknown")
            reason = target.get("reason", "")
            parts.append(f"- `{fp}`")
            if reason:
                parts.append(f" — {reason}")
    
    # Similar resolved tickets (if available)
    similar = snapshot.get("similar_resolved", [])
    if similar:
        parts.append(f"\n\n## Similar Resolved Tickets\n")
        for item in similar[:3]:
            entity = item.get("entity", {})
            parts.append(f"- {entity.get('work_key', 'unknown')}: {entity.get('title', 'Untitled')}")
            if item.get("pr_urls"):
                parts.append(f"  PRs: {', '.join(item['pr_urls'][:2])}")
    
    # Contradictions (if any)
    contradictions = snapshot.get("contradictions", [])
    if contradictions:
        parts.append("\n\n## ⚠️ Contradictions Detected\n")
        for contra in contradictions[:3]:
            parts.append(f"- {contra}")
    
    return "\n".join(parts)


def format_work_search_results(results: list[dict[str, Any]]) -> str:
    """Format work search results as a list.
    
    Args:
        results: List of work entities with score/title/key
        
    Returns:
        Formatted markdown string
    """
    if not results:
        return "No work items found matching your query."
    
    parts = [f"Found {len(results)} work item{'s' if len(results) != 1 else ''}:\n"]
    for i, item in enumerate(results, 1):
        work_key = item.get("work_key", "unknown")
        title = item.get("title", "Untitled")
        status = item.get("status")
        provider = item.get("provider")
        score = item.get("score", 0.0)

        line = f"{i}. **{work_key}**: {title}"
        if status:
            line += f" ({status})"
        if provider:
            line += f" [{provider}]"
        line += f" [confidence: {score:.2f}]"
        parts.append(line)
    
    return "\n".join(parts)
