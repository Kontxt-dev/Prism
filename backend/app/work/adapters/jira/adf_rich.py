"""Rich ADF → markdown converter for Jira descriptions/comments."""

from __future__ import annotations

from typing import Any


def adf_to_markdown(node: Any) -> str:
    """Convert Atlassian Document Format JSON to structured markdown."""
    if node is None:
        return ""
    if isinstance(node, str):
        return node
    if isinstance(node, list):
        return "\n".join(filter(None, (adf_to_markdown(item) for item in node))).strip()
    if not isinstance(node, dict):
        return str(node)

    node_type = node.get("type")
    content = node.get("content") or []
    text = node.get("text") or ""
    marks = node.get("marks") or []

    if node_type == "text":
        out = text
        for mark in marks:
            mtype = mark.get("type")
            if mtype == "code":
                out = f"`{out}`"
            elif mtype == "strong":
                out = f"**{out}**"
            elif mtype == "em":
                out = f"*{out}*"
            elif mtype == "link":
                href = (mark.get("attrs") or {}).get("href") or ""
                out = f"[{out}]({href})" if href else out
        return out

    if node_type == "hardBreak":
        return "\n"

    if node_type == "paragraph":
        return "".join(adf_to_markdown(c) for c in content) + "\n"

    if node_type in {"heading"}:
        level = int((node.get("attrs") or {}).get("level") or 1)
        prefix = "#" * max(1, min(level, 6))
        return f"{prefix} {''.join(adf_to_markdown(c) for c in content)}\n"

    if node_type == "bulletList":
        lines = []
        for item in content:
            item_text = adf_to_markdown(item).strip()
            for line in item_text.splitlines() or [""]:
                lines.append(f"- {line}" if not line.startswith("- ") else line)
        return "\n".join(lines) + "\n"

    if node_type == "orderedList":
        lines = []
        for i, item in enumerate(content, start=1):
            item_text = adf_to_markdown(item).strip()
            lines.append(f"{i}. {item_text}")
        return "\n".join(lines) + "\n"

    if node_type == "listItem":
        return "".join(adf_to_markdown(c) for c in content)

    if node_type == "codeBlock":
        lang = (node.get("attrs") or {}).get("language") or ""
        body = "".join(adf_to_markdown(c) for c in content)
        return f"```{lang}\n{body}\n```\n"

    if node_type == "blockquote":
        body = adf_to_markdown(content).strip()
        return "\n".join(f"> {line}" for line in body.splitlines()) + "\n"

    if node_type == "rule":
        return "\n---\n"

    if node_type == "table":
        rows_md: list[str] = []
        for r_idx, row in enumerate(content):
            cells = row.get("content") or []
            cell_texts = [adf_to_markdown(c).strip().replace("\n", " ") for c in cells]
            rows_md.append("| " + " | ".join(cell_texts) + " |")
            if r_idx == 0:
                rows_md.append("| " + " | ".join("---" for _ in cell_texts) + " |")
        return "\n".join(rows_md) + "\n"

    if node_type in {"tableRow", "tableCell", "tableHeader"}:
        return "".join(adf_to_markdown(c) for c in content)

    if node_type == "mention":
        attrs = node.get("attrs") or {}
        name = attrs.get("text") or attrs.get("id") or "user"
        return f"@{str(name).lstrip('@')}"

    if node_type == "emoji":
        attrs = node.get("attrs") or {}
        return str(attrs.get("shortName") or attrs.get("text") or "")

    if node_type == "taskList":
        lines = []
        for item in content:
            attrs = item.get("attrs") or {}
            checked = attrs.get("state") == "DONE"
            mark = "x" if checked else " "
            body = adf_to_markdown(item).strip()
            lines.append(f"- [{mark}] {body}")
        return "\n".join(lines) + "\n"

    if node_type == "taskItem":
        return "".join(adf_to_markdown(c) for c in content)

    if node_type == "panel":
        body = adf_to_markdown(content).strip()
        return "\n".join(f"> {line}" for line in body.splitlines()) + "\n"

    if node_type == "mediaSingle" or node_type == "media":
        attrs = node.get("attrs") or {}
        alt = attrs.get("alt") or attrs.get("id") or "media"
        return f"[attachment:{alt}]"

    # Generic: recurse content
    if content:
        return "".join(adf_to_markdown(c) for c in content)
    return text
