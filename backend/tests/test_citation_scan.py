"""Citation scanning — replaces `_MARKDOWN_PATH_RE`, which mis-fired both ways."""

from __future__ import annotations

import pytest

from app.intelligence.citation_scan import looks_like_path, scan_citations

FENCE = "```"


@pytest.mark.parametrize(
    "token,expected",
    [
        ("src/flask/app.py", True),
        ("app.py", True),
        ("api.spec.ts", True),
        ("config/settings.yaml", True),  # regex had no .yaml — config cites went unchecked
        ("pyproject.toml", True),
        (".github/workflows/lock.yaml", True),
        ("Dockerfile", True),
        ("flask.sessions.py", False),  # dotted module, not a file
        ("self.add_url_rule", False),
        ("t.Any", False),
        ("1.5", False),
        ("e.g", False),
        ("src/flask/", False),
        ("a//b.py", False),
    ],
)
def test_path_predicate(token: str, expected: bool):
    assert looks_like_path(token) is expected


def test_fenced_code_is_not_a_citation():
    text = "\n".join(
        [
            "## Context",
            "Here is the analog:",
            "",
            FENCE + "python",
            "# see src/flask/app.py for the real thing",
            FENCE,
            "",
            "## Files Likely Touched",
            "- `src/flask/sessions.py`",
        ]
    )
    paths = [c.path for c in scan_citations(text)]
    assert paths == ["src/flask/sessions.py"]
    assert "src/flask/app.py" in [c.path for c in scan_citations(text, include_fences=True)]


@pytest.mark.parametrize(
    "line,expected",
    [
        ("`src/flask/sessions.py:260-271`: the interface", ("src/flask/sessions.py", 260, 271)),
        ("`src/flask/app.py` (lines 214-226) holds defaults", ("src/flask/app.py", 214, 226)),
        ("see src/flask/app.py (line 214)", ("src/flask/app.py", 214, 214)),
        ("src/flask/app.py:214", ("src/flask/app.py", 214, 214)),
        ("defined in src/flask/app.py.", ("src/flask/app.py", None, None)),
    ],
)
def test_line_ranges(line: str, expected: tuple[str, int | None, int | None]):
    found = scan_citations(line)
    assert len(found) == 1
    assert (found[0].path, found[0].start_line, found[0].end_line) == expected


def test_citations_carry_their_section_and_line():
    text = "## Context\nAnalog `a/b.py:1-5`.\n\n## Out of Scope\n- `c/d.py` is unrelated.\n"
    by_path = {c.path: c for c in scan_citations(text)}
    assert by_path["a/b.py"].section == "context"
    assert by_path["c/d.py"].section == "out of scope"
    assert by_path["c/d.py"].source_line == 5


def test_trailing_punctuation_is_not_part_of_the_path():
    assert [c.path for c in scan_citations("Look at `app/main.py`, then app/util.py.")] == [
        "app/main.py",
        "app/util.py",
    ]
