"""Structural markdown parsing — the cases the old section regexes got wrong."""

from __future__ import annotations

from app.intelligence.markdown_doc import parse_markdown, split_sentences

FENCE = "```"


def test_heading_inside_a_fence_is_not_a_section():
    doc = parse_markdown(
        "\n".join(
            [
                "## Context",
                "Grounded stuff.",
                "",
                FENCE + "markdown",
                "## Files Likely Touched",
                "- totally/fake.py",
                FENCE,
                "",
                "## Files Likely Touched",
                "- src/flask/app.py",
            ]
        )
    )
    assert [s.key for s in doc.sections] == ["context", "files likely touched"]
    section = doc.section("Files Likely Touched")
    assert section is not None
    assert "src/flask/app.py" in section.prose
    assert "totally/fake.py" not in section.prose


def test_context_section_survives_a_fence_containing_a_heading():
    doc = parse_markdown(
        "\n".join(
            [
                "## Context",
                "Real evidence here.",
                FENCE,
                "## not a heading",
                FENCE,
                "Still context.",
                "",
                "## Requirements",
                "do the thing",
            ]
        )
    )
    context = doc.section("Context")
    assert context is not None
    assert "Real evidence here." in context.text
    assert "Still context." in context.text
    assert "do the thing" not in context.text


def test_heading_variants_are_all_found():
    for variant in (
        "## Open Questions",
        "###  Open Questions",
        "  ## Open Questions",
        "## open questions:",
        "**Open Questions**",
        "Open Questions\n---------",
    ):
        assert parse_markdown(variant).has_section("Open Questions"), variant


def test_non_headings_stay_body_text():
    for variant in ("#NotAHeading", "####### too deep", "    ## indented code"):
        assert not parse_markdown(variant).has_section("NotAHeading")
        assert not parse_markdown(variant).has_section("too deep")
        assert not parse_markdown(variant).has_section("indented code")


def test_tilde_fence_and_longer_closing_fence():
    doc = parse_markdown("~~~\n## fake\n~~~\n\n## real\nbody\n")
    assert [s.key for s in doc.sections if s.level] == ["real"]

    doc2 = parse_markdown("````\n```\n## still fenced\n````\n\n## real\n")
    assert [s.key for s in doc2.sections if s.level] == ["real"]


def test_prose_drops_fenced_code():
    doc = parse_markdown("before\n" + FENCE + "py\nsecret_code()\n" + FENCE + "\nafter")
    assert "secret_code" not in doc.prose
    assert "before" in doc.prose and "after" in doc.prose


def test_prose_blocks_keep_list_items_separate():
    doc = parse_markdown("- first item\n- second item\n\nA paragraph that\nwraps across lines.")
    blocks = [text for _line, text in doc.prose_blocks()]
    assert blocks == [
        "- first item",
        "- second item",
        "A paragraph that wraps across lines.",
    ]


def test_split_sentences_ignores_abbreviations_and_versions():
    assert split_sentences("See e.g. the werkzeug docs. Version 2.3.1 changed this.") == [
        "See e.g. the werkzeug docs.",
        "Version 2.3.1 changed this.",
    ]
    assert split_sentences("Defined in app.py. Then registered later.") == [
        "Defined in app.py.",
        "Then registered later.",
    ]
    assert split_sentences("Written by J. R. Smith today.") == ["Written by J. R. Smith today."]


def test_section_at_locates_the_owning_heading():
    doc = parse_markdown("## A\nline a\n\n## B\nline b\n")
    assert doc.section_at(2).key == "a"
    assert doc.section_at(5).key == "b"
