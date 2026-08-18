"""Tests for rich ADF markdown conversion."""

from app.work.adapters.jira.adf_rich import adf_to_markdown


def test_adf_paragraph_and_mention():
    doc = {
        "type": "doc",
        "content": [
            {
                "type": "paragraph",
                "content": [
                    {"type": "text", "text": "Hello "},
                    {"type": "mention", "attrs": {"text": "@alice"}},
                ],
            },
            {
                "type": "table",
                "content": [
                    {
                        "type": "tableRow",
                        "content": [
                            {
                                "type": "tableHeader",
                                "content": [{"type": "text", "text": "Col"}],
                            }
                        ],
                    },
                    {
                        "type": "tableRow",
                        "content": [
                            {
                                "type": "tableCell",
                                "content": [{"type": "text", "text": "Val"}],
                            }
                        ],
                    },
                ],
            },
        ],
    }
    md = adf_to_markdown(doc)
    assert "Hello" in md
    assert "@alice" in md
    assert "| Col |" in md
    assert "| Val |" in md
