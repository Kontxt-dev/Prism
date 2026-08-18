"""Parse work item pins from user messages."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal


@dataclass
class WorkPin:
    """A pinned work item reference."""

    type: Literal["jira_key", "notion_url", "notion_id"]
    value: str
    display: str


def extract_pins(text: str) -> tuple[list[WorkPin], str]:
    """Extract work pins from text and return cleaned text.
    
    Supports:
    - @KAN-115 (Jira key)
    - @https://notion.so/... (Notion URL)
    - @notion:abc123 (Notion ID)
    
    Args:
        text: User message text
        
    Returns:
        Tuple of (pins, cleaned_text)
    """
    pins: list[WorkPin] = []
    cleaned = text
    
    # Pattern: @JIRA-123
    jira_pattern = r"@([A-Z][A-Z0-9]+-\d+)\b"
    for match in re.finditer(jira_pattern, text):
        key = match.group(1)
        pins.append(WorkPin(type="jira_key", value=key, display=key))
        cleaned = cleaned.replace(match.group(0), "")
    
    # Pattern: @https://notion.so/... or @notion.so/...
    notion_url_pattern = r"@(https?://)?notion\.so/[^\s]+"
    for match in re.finditer(notion_url_pattern, text):
        url = match.group(0).lstrip("@")
        if not url.startswith("http"):
            url = f"https://{url}"
        # Extract page ID from URL (last segment or p= param)
        page_id_match = re.search(r"([a-f0-9]{32})", url)
        if page_id_match:
            page_id = page_id_match.group(1)
            pins.append(WorkPin(type="notion_url", value=url, display=f"notion:{page_id[:8]}..."))
        cleaned = cleaned.replace(match.group(0), "")
    
    # Pattern: @notion:abc123...
    notion_id_pattern = r"@notion:([a-f0-9-]+)"
    for match in re.finditer(notion_id_pattern, text):
        notion_id = match.group(1)
        pins.append(WorkPin(type="notion_id", value=f"notion:{notion_id}", display=f"notion:{notion_id[:8]}..."))
        cleaned = cleaned.replace(match.group(0), "")
    
    # Clean up extra whitespace
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    
    return pins, cleaned
