"""Golden tests for the shared Prism context prompt formatter."""

from app.context.prompt_formatter import format_context_block


def test_format_context_block_empty_when_no_evidence():
    assert format_context_block(project_name="demo") == ""
    assert format_context_block(symbols=[], memories=[], pack={}) == ""


def test_format_context_block_matches_extension_structure():
    text = format_context_block(
        project_name="Prism",
        query_class="architecture",
        confidence=0.87,
        answerability={"answerable": False, "missing_entities": ["FooBar"]},
        instructions="Answer ONLY using the Prism evidence below.",
        symbols=[
            {
                "qualified_name": "app.auth.login",
                "file_path": "app/auth.py",
                "lines": "10-40",
                "summary": "Login handler",
                "code": "def login():\n    pass",
            }
        ],
        memories=[
            {
                "kind": "fact",
                "provider": "chatgpt",
                "fact_text": "Auth uses JWT cookies",
            },
            {
                "kind": "episode",
                "provider": "claude",
                "response_summary": "Discussed session expiry",
            },
        ],
        work_items=[
            {
                "kind": "ticket",
                "key": "PRISM-1",
                "title": "Fix auth",
                "status": "open",
            }
        ],
        warnings=["Thin coverage on refresh tokens"],
        pack={
            "definitions": [
                {
                    "qualified_name": "TokenService",
                    "kind": "class",
                    "file_path": "app/tokens.py",
                    "start_line": 1,
                    "end_line": 20,
                    "chunk_text": "class TokenService: ...",
                }
            ],
            "coverage": {
                "uncovered_entities": ["FooBar"],
                "uncovered_obligations": [{"id": "obl-1", "description": "rate limit"}],
            },
        },
    )

    assert text.startswith("\n\n[Prism context — Prism | class=architecture | confidence=0.87 | insufficient]\n")
    assert text.endswith("\n[/Prism context]\n\n")
    assert "RULES: Answer ONLY using the Prism evidence below." in text
    assert "PRIMARY EVIDENCE:" in text
    assert "- app.auth.login (app/auth.py:10-40) — Login handler" in text
    assert "```\ndef login():\n    pass\n```" in text
    assert "DEFINITIONS (followed):" in text
    assert "- TokenService (app/tokens.py:1-20)" in text
    assert "UNCOVERED ENTITIES:\n- FooBar" in text
    assert "UNCOVERED OBLIGATIONS:\n- obl-1: rate limit" in text
    assert "VERIFIED FACTS (Prism memory):\n- FACT: [chatgpt] Auth uses JWT cookies" in text
    assert "RELATED PRIOR QUERIES (not authoritative):\n- prior Q: [claude] Discussed session expiry" in text
    assert "RELATED WORK:\n- PRISM-1: Fix auth [open]" in text
    assert "WARNINGS:\n- Thin coverage on refresh tokens" in text


def test_format_context_block_work_code_target():
    text = format_context_block(
        project_name="P",
        symbols=[{"qualified_name": "x", "file_path": "a.py", "lines": "1"}],
        work_items=[
            {
                "kind": "work_code_target",
                "file_path": "a.py",
                "reason": "linked from ticket",
            }
        ],
    )
    assert "RELATED WORK:\n- code target: a.py (linked from ticket)" in text
