"""Tests for product task-kind classification (not QueryClass)."""

from __future__ import annotations

from app.intelligence.query_classify import QueryClass, classify_query
from app.intelligence.task_kind import (
    CHANGE_EXISTING,
    CHITCHAT,
    EXPLAIN,
    IMPLEMENT_NEW,
    MECHANICAL_EDIT,
    classify_task_kind,
    refine_task_kind,
    should_skip_drill,
    should_skip_prepack,
    should_skip_verification,
)


def test_how_question_is_explain_not_implement():
    assert classify_task_kind("How does payment retry work?") == EXPLAIN
    assert classify_task_kind("Where is the auth middleware?") == EXPLAIN


def test_query_class_feature_still_includes_how():
    # Retrieval profile is unchanged — FEATURE is not task kind.
    qc = classify_query("How does payment retry work?")
    assert qc.query_class == QueryClass.FEATURE


def test_enhance_without_build_verb_is_implement_new():
    kind = classify_task_kind("settings page for orgs", mode="enhance")
    assert kind == IMPLEMENT_NEW
    assert kind != CHITCHAT


def test_enhance_never_chitchat():
    assert classify_task_kind("hello", mode="enhance") == IMPLEMENT_NEW
    assert classify_task_kind("hi", mode="chat") == CHITCHAT


def test_add_more_context_with_canvas_is_not_implement_new():
    kind = classify_task_kind(
        "add more context about retries",
        mode="enhance",
        canvas_content="## Task\nFix retries\n",
    )
    assert kind == CHANGE_EXISTING
    assert not should_skip_prepack(kind)


def test_mechanical_edit_with_canvas():
    kind = classify_task_kind(
        "shorten the requirements section",
        mode="enhance",
        canvas_content="## Task\nDo the thing\n",
    )
    assert kind == MECHANICAL_EDIT
    assert should_skip_prepack(kind)
    assert should_skip_verification(kind)


def test_build_verb_without_canvas_is_implement_new():
    assert classify_task_kind("implement dark mode toggle") == IMPLEMENT_NEW


def test_refine_scaffold_mode_forces_implement_new():
    class Fake:
        mode = "scaffold"
        symbols = []
        pack = {}
        answerability = {}

    assert refine_task_kind(EXPLAIN, Fake(), mode="enhance") == IMPLEMENT_NEW


def test_skip_drill_requires_subject_grounding():
    assert should_skip_drill(EXPLAIN, content_spans=2) is False
    assert should_skip_drill(IMPLEMENT_NEW, content_spans=4) is False
    assert should_skip_drill(CHANGE_EXISTING, content_spans=2) is False
    assert should_skip_drill(
        CHANGE_EXISTING, content_spans=2, missing_obligations=True
    ) is False
    grounded = [
        {
            "kind": "function",
            "chunk_kind": "function",
            "chunk_text": "export function useAiChat() { return null }",
            "file_path": "src/hooks/use-ai-chat.ts",
        }
    ]
    assert (
        should_skip_drill(
            EXPLAIN,
            content_spans=2,
            query="How does useAiChat work?",
            symbols=grounded,
        )
        is True
    )
    assert (
        should_skip_drill(
            EXPLAIN,
            content_spans=2,
            query="How does useAiChat work?",
            symbols=grounded,
            hop_pending=True,
        )
        is False
    )


def test_enhance_implement_new_does_not_flip_to_change():
    class Analog:
        mode = "grounded"
        symbols = [
            {
                "kind": "function",
                "chunk_kind": "function",
                "file_path": "src/ads/CampaignTable.tsx",
                "chunk_text": "export function CampaignTable() { return null }",
                "match_channels": ["read_file"],
                "code": "export function CampaignTable() { return null }",
            }
        ]
        pack = {}
        answerability = {"answerable": True}

    assert refine_task_kind(IMPLEMENT_NEW, Analog(), mode="enhance") == IMPLEMENT_NEW
    assert refine_task_kind(IMPLEMENT_NEW, Analog(), mode="chat") == CHANGE_EXISTING
