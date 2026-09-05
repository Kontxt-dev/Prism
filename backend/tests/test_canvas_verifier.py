"""Canvas verifier and cancel persist guard."""

from __future__ import annotations

from app.intelligence.canvas_verifier import (
    apply_canvas_edits,
    should_persist_canvas_partial,
    strip_canvas,
    verify_canvas,
)
from app.intelligence.task_kind import IMPLEMENT_NEW


def _read(path: str, extra_channels=None) -> dict:
    channels = ["read_file"] + list(extra_channels or [])
    return {
        "file_path": path,
        "kind": "file_read",
        "match_channels": channels,
        "code": "export function App() { return null }",
        "lines": "1-10",
    }


def test_invented_existing_path_fails():
    report = verify_canvas(
        text="Touch `billing/InvoiceService.ts:1-20` which already wires invoices.",
        task_kind=IMPLEMENT_NEW,
        symbols=[_read("app/App.tsx", ["scaffold_seam"])],
        seam_paths=["app/App.tsx"],
    )
    assert report.ok is False
    assert any("not in retrieved" in v.lower() or "cited existing" in v.lower() for v in report.violations)


def test_proposed_next_to_analog_passes():
    symbols = [
        _read("app/billing/payments.ts"),
        {
            "file_path": "app/billing",
            "match_channels": ["scaffold_listing"],
            "code": "payments.ts\n",
            "kind": "dir",
        },
    ]
    text = (
        "## Task\nAdd invoicing analog to payments.\n\n"
        "## Context\nAnalog `app/billing/payments.ts:1-10` — `export function App`.\n\n"
        "## Files Likely Touched\n- Existing to extend: `app/billing/payments.ts`\n"
        "- New to create (proposed): `app/billing/invoices.ts`\n\n"
        "## Open Questions\n- What is the invoice schema?\n"
    )
    report = verify_canvas(
        text=text,
        task_kind=IMPLEMENT_NEW,
        symbols=symbols,
        listing_dirs=["app/billing"],
        analog_present=True,
        seam_paths=["app/App.tsx"],
    )
    assert report.ok is True


def test_already_exists_fails():
    report = verify_canvas(
        text="Invoicing already exists in this repo.",
        task_kind=IMPLEMENT_NEW,
        symbols=[_read("app/App.tsx", ["scaffold_seam"])],
        seam_paths=["app/App.tsx"],
        analog_present=True,
    )
    assert report.ok is False
    assert any("already exists" in v.lower() for v in report.violations)


def test_root_cause_on_implement_new_fails():
    report = verify_canvas(
        text="## Root Cause\nSomething is broken.\n",
        task_kind=IMPLEMENT_NEW,
        symbols=[_read("app/App.tsx", ["scaffold_seam"])],
        seam_paths=["app/App.tsx"],
        analog_present=True,
    )
    assert report.ok is False
    assert any("root cause" in v.lower() for v in report.violations)


def test_cancel_must_not_persist():
    assert should_persist_canvas_partial(cancelled=True, verified_ok=False) is False
    assert should_persist_canvas_partial(cancelled=True, verified_ok=True) is False
    assert should_persist_canvas_partial(cancelled=False, verified_ok=True) is True


def test_strip_keeps_context():
    draft = "## Task\nAdd invoicing\n\n## Context\nAnalog `app/billing/payments.ts:1-10`.\n\n## Root Cause\nbad\n"
    stripped = strip_canvas(draft, "Add invoicing", ["Root Cause must be omitted for new-feature canvases."])
    assert "## Task" in stripped
    assert "## Context" in stripped
    assert "payments.ts" in stripped
    assert "## Open Questions" in stripped
    assert "## Root Cause" not in stripped


def test_files_likely_touched_must_be_opened():
    from app.intelligence.task_kind import CHANGE_EXISTING

    report = verify_canvas(
        text=(
            "## Task\nFix retries\n\n"
            "## Files Likely Touched\n- `invented/FooService.ts:1-10`\n"
        ),
        task_kind=CHANGE_EXISTING,
        symbols=[_read("app/retry.ts")],
    )
    assert report.ok is False
    assert any("unopened" in v.lower() for v in report.violations)


def test_debug_needs_root_cause_or_open_questions():
    from app.intelligence.task_kind import DEBUG

    report = verify_canvas(
        text="## Task\nFix the crash\n\n## Context\nSee `app/a.py:1-10`.\n",
        task_kind=DEBUG,
        symbols=[_read("app/a.py")],
    )
    assert report.ok is False
    assert any("root cause" in v.lower() or "open questions" in v.lower() for v in report.violations)


def test_unopened_analog_dir_path_without_proposed_fails():
    symbols = [
        _read("app/billing/payments.ts"),
        {
            "file_path": "app/billing",
            "match_channels": ["scaffold_listing"],
            "code": "payments.ts\n",
            "kind": "dir",
        },
    ]
    report = verify_canvas(
        text="Touch `app/billing/InvoiceService.ts:1-10` which already wires invoices.",
        task_kind=IMPLEMENT_NEW,
        symbols=symbols,
        listing_dirs=["app/billing"],
        analog_present=True,
        seam_paths=["app/App.tsx"],
    )
    assert report.ok is False
    assert any("not in retrieved" in v.lower() or "cited existing" in v.lower() for v in report.violations)


def test_listing_dirs_come_from_listing_symbols_not_file_paths():
    from app.intelligence.canvas_verifier import listing_dirs_from_context

    dirs = listing_dirs_from_context(
        {
            "symbols": [
                _read("app/billing/payments.ts"),
                {
                    "file_path": "app/billing",
                    "match_channels": ["scaffold_listing"],
                    "kind": "listing",
                },
            ],
            "auto_read_paths": ["app/billing/payments.ts"],
        }
    )
    assert "app/billing" in dirs
    assert "app/billing/payments.ts" not in dirs


def test_strip_and_apply_edits():
    canvas = "## Task\nDo x\n\n## Context\nwrong\n"
    out = apply_canvas_edits(canvas, [{"find": "wrong", "replace": "right"}])
    assert "right" in out
    stripped = strip_canvas(out, "Do x", ["Cited existing path not in retrieved content: fake.ts"])
    assert "## Task" in stripped
    assert "## Context" in stripped
    assert "## Open Questions" in stripped
    assert "Root Cause" not in stripped


def test_one_proposed_elsewhere_does_not_excuse_every_invented_path():
    """The old check searched the whole document for "proposed"."""
    symbols = [
        _read("app/billing/payments.ts"),
        {
            "file_path": "app/billing",
            "match_channels": ["scaffold_listing"],
            "code": "payments.ts\n",
            "kind": "dir",
        },
    ]
    text = (
        "## Task\nAdd invoicing.\n\n"
        "## Context\nAnalog `app/billing/payments.ts:1-10`.\n\n"
        "## Requirements\nFollow the proposed approach.\n\n"
        "## Files Likely Touched\n"
        "- `app/billing/InvoiceService.ts:1-20` wires invoices today.\n"
        "- `app/billing/LedgerService.ts` handles the ledger.\n\n"
        "## Open Questions\n- Schema?\n"
    )
    report = verify_canvas(
        text=text,
        task_kind=IMPLEMENT_NEW,
        symbols=symbols,
        listing_dirs=["app/billing"],
        analog_present=True,
        seam_paths=["app/App.tsx"],
    )
    assert report.ok is False
    invented = [v for v in report.violations if "not in retrieved" in v]
    assert len(invented) == 2


def test_proposal_marker_on_the_list_header_covers_its_items():
    symbols = [
        _read("app/billing/payments.ts"),
        {
            "file_path": "app/billing",
            "match_channels": ["scaffold_listing"],
            "code": "payments.ts\n",
            "kind": "dir",
        },
    ]
    text = (
        "## Task\nAdd invoicing.\n\n"
        "## Context\nAnalog `app/billing/payments.ts:1-10`.\n\n"
        "## Files Likely Touched\n"
        "New files to create:\n"
        "- `app/billing/invoices.ts`\n\n"
        "## Open Questions\n- Schema?\n"
    )
    report = verify_canvas(
        text=text,
        task_kind=IMPLEMENT_NEW,
        symbols=symbols,
        listing_dirs=["app/billing"],
        analog_present=True,
        seam_paths=["app/App.tsx"],
    )
    assert report.ok is True, report.violations


def test_paths_quoted_in_a_code_fence_are_not_citations():
    fence = chr(96) * 3
    text = (
        "## Task\nFix retries\n\n"
        "## Context\nThe analog:\n\n"
        + fence
        + "python\n# mirrors invented/Ghost.ts behaviour\n"
        + fence
        + "\n\n"
        "## Files Likely Touched\n- `app/retry.ts`\n"
    )
    from app.intelligence.task_kind import CHANGE_EXISTING

    report = verify_canvas(text=text, task_kind=CHANGE_EXISTING, symbols=[_read("app/retry.ts")])
    assert report.ok is True, report.violations


def test_already_exists_inside_a_fence_is_not_a_claim():
    fence = chr(96) * 3
    text = (
        "## Task\nAdd invoicing.\n\n"
        "## Context\n" + fence + "\n# invoicing already exists here\n" + fence + "\n"
    )
    report = verify_canvas(
        text=text,
        task_kind=IMPLEMENT_NEW,
        symbols=[_read("app/App.tsx", ["scaffold_seam"])],
        seam_paths=["app/App.tsx"],
        analog_present=True,
    )
    assert not any("already exists" in v.lower() for v in report.violations)


def test_open_questions_as_a_bold_pseudo_heading_counts():
    report = verify_canvas(
        text="## Task\nFix the crash\n\n**Open Questions**\n- Which handler?\n",
        task_kind="debug",
        symbols=[_read("app/a.py")],
    )
    assert not any("open questions" in v.lower() for v in report.violations)
