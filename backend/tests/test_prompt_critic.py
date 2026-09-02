"""Prompt critic: fail-loud on invented paths, existing CREATE, bodies, empty sections."""

from __future__ import annotations

from app.planning.formatted_prompt import REQUIRED_SECTIONS, composer_context, render_formatted_prompt
from app.planning.ledger import LAYER_KEYS, change_entry, create_entry, new_ledger
from app.planning.prompt_critic import critique, structural_errors


def _covered(ledger) -> None:
    for key in LAYER_KEYS:
        ledger.task_ledger["layer_coverage"][key] = {"state": "covered", "reason": f"{key} present"}


def _valid_pair():
    indexed = {
        "backend/app/index/enrichment_queue.py",
        "backend/app/intelligence/generation_quality.py",
    }
    ledger = new_ledger("add retry for failed enrichments")
    _cover_all = _covered
    _cover_all(ledger)
    ledger.upsert_change(
        "modify",
        change_entry(
            path="backend/app/index/enrichment_queue.py",
            symbols=["_run_chunk_contexts_step"],
            why="Job failure is detected here",
            change="Re-enqueue with attempt count",
            do_not="Do not add HTTP here",
        ),
    )
    ledger.upsert_change(
        "create",
        create_entry(
            path="backend/app/intelligence/retry_policy.py",
            purpose="Shared backoff",
            pattern_from="backend/app/intelligence/generation_quality.py",
            public_surface=["should_retry(error, attempt) -> bool"],
            what_goes_here="Policy only. No queue I/O.",
        ),
    )
    ledger.add_fact("retries belong in the queue", evidence_paths=["backend/app/index/enrichment_queue.py"])
    return ledger, indexed


def test_renderer_emits_all_nine_sections():
    ledger, _ = _valid_pair()
    text = render_formatted_prompt(ledger)
    for section in REQUIRED_SECTIONS:
        assert f"## {section}" in text


def test_invented_modify_fails():
    ledger, indexed = _valid_pair()
    ledger.upsert_change("modify", change_entry(path="not/in/index.py", why="invented"))
    text = render_formatted_prompt(ledger)
    ok, errors = critique(text, ledger, indexed_files=indexed)
    assert ok is False
    assert any("invented" in e for e in errors)


def test_create_that_exists_fails():
    ledger, indexed = _valid_pair()
    ledger.task_ledger["change_set"]["create"] = []
    ledger.upsert_change(
        "create",
        create_entry(
            path="backend/app/index/enrichment_queue.py",
            purpose="wrong",
            pattern_from="backend/app/intelligence/generation_quality.py",
        ),
    )
    text = render_formatted_prompt(ledger)
    ok, errors = critique(text, ledger, indexed_files=indexed)
    assert ok is False
    assert any("already exists" in e for e in errors)


def test_code_fence_body_fails():
    ledger, indexed = _valid_pair()
    text = render_formatted_prompt(ledger)
    text += (
        "\n```python\n"
        "def should_retry(error, attempt):\n"
        "    if attempt > 3:\n"
        "        return False\n"
        "    sleep(attempt)\n"
        "    return True\n"
        "```\n"
    )
    errors = structural_errors(text)
    assert any("implementation body" in e for e in errors)
    ok, _ = critique(text, ledger, indexed_files=indexed)
    assert ok is False


def test_empty_section_fails():
    ledger, indexed = _valid_pair()
    text = render_formatted_prompt(ledger)
    text = text.replace("## Task ladder\n", "## Task ladder\n## PLACEHOLDER\n")
    # Force Task ladder body empty by collapsing to the next heading
    parts = text.split("## Task ladder")
    text = parts[0] + "## Task ladder\n\n## Invariants / constraints" + parts[1].split("## Invariants / constraints", 1)[1]
    errors = structural_errors(text)
    assert any("empty section: Task ladder" in e or "missing section" in e for e in errors)


def test_abstain_empty_passes_nonempty_fails_unless_allowed():
    ledger, indexed = _valid_pair()
    text = render_formatted_prompt(ledger, allow_abstain=False)
    ok, errors = critique(text, ledger, indexed_files=indexed)
    assert ok is True, errors

    ledger.task_ledger["allow_abstain_ship"] = False
    dirty = text.replace("## ABSTAIN\n(empty)", "## ABSTAIN\n- D1: unresolved")
    ok, errors = critique(dirty, ledger, indexed_files=indexed, allow_abstain=False)
    assert ok is False
    assert any("ABSTAIN" in e for e in errors)
    ok, _ = critique(dirty, ledger, indexed_files=indexed, allow_abstain=True)
    assert ok is True


def test_missing_layer_does_not_fail_prompt_critic():
    ledger, indexed = _valid_pair()
    ledger.task_ledger["layer_coverage"]["tests"] = {"state": "missing", "reason": "no tests"}
    text = render_formatted_prompt(ledger)
    ok, errors = critique(text, ledger, indexed_files=indexed)
    assert ok is True, errors
    assert not any("layer:tests" in e for e in errors)


def test_abstain_banner_when_allowed():
    ledger, indexed = _valid_pair()
    ledger.task_ledger["open_decisions"] = [
        {"id": "D1", "concern": "channel", "why_blocking": "email vs in-app"}
    ]
    text = render_formatted_prompt(ledger, allow_abstain=True)
    assert "Unresolved decisions" in text
    assert "D1" in text
    ok, errors = critique(text, ledger, indexed_files=indexed, allow_abstain=True)
    assert ok is True, errors
    ctx = composer_context(ledger)
    assert "task_ledger" in ctx
    assert "CHANGE SET" in ctx


def test_boilerplate_change_fails_prompt_critic():
    ledger, indexed = _valid_pair()
    ledger.task_ledger["change_set"]["modify"][0]["change"] = "Adapt this file to the requested feature"
    text = render_formatted_prompt(ledger)
    ok, errors = critique(text, ledger, indexed_files=indexed)
    assert ok is False
    assert any("boilerplate" in e for e in errors)


def test_decisions_section_is_answer_log_only():
    ledger, _indexed = _valid_pair()
    ledger.task_ledger["answer_log"] = [
        {"round": 0, "question_id": "D1", "option_id": "opt_a", "implies": "MODIFY backend/app/index/enrichment_queue.py"}
    ]
    text = render_formatted_prompt(ledger)
    decisions = text.split("## Decisions", 1)[1].split("## Architecture", 1)[0]
    assert "(user) D1 = opt_a" in decisions
    assert "retries belong in the queue" not in decisions
    architecture = text.split("## Architecture", 1)[1].split("## Complete CHANGE SET", 1)[0]
    assert "retries belong in the queue" in architecture


def test_centralized_create_requires_create_path():
    from app.planning.prompt_critic import contract_policy_errors

    ledger = new_ledger("sync label")
    ledger.progress["semantic_parse"] = {
        "decision_pattern": {"kind": "centralized_create", "create_paths": ["src/components/connector/LastSyncedAtLabel.tsx"]},
    }
    ledger.upsert_change(
        "modify",
        change_entry(path="src/stores/useTeamStore.ts", why="state", change="Expose sync metadata"),
    )
    errors = contract_policy_errors(ledger)
    assert any("centralized_create" in e for e in errors)
