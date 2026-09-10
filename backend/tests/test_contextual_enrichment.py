"""Contextual chunk enrichment tests."""

from __future__ import annotations

from app.intelligence.contextual_chunk import chunk_embed_document


def test_chunk_embed_document_includes_model_context():
    doc = chunk_embed_document(
        {
            "file_path": "app/temporal/instagram/workflow.py",
            "language": "python",
            "start_line": 280,
            "end_line": 288,
            "text": "await workflow.execute_activity(create_semantic_view_activity",
            "model_context": "Instagram historical sync rebuilds semantic view after Snowflake load.",
        }
    )
    assert "File: app/temporal/instagram/workflow.py" in doc
    assert "Instagram historical sync" in doc
    assert "create_semantic_view_activity" in doc
