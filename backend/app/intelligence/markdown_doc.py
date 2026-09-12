"""Structural markdown parsing for canvas/answer verification.

The verifiers used to slice canvases with regexes like
``^##\\s+Files Likely Touched.*?(?=^##\\s|\\Z)``. That is wrong for any document
a model actually emits: a ``## `` line inside a fenced code block terminates (or
becomes) the section, an indented or ``###`` heading is invisible, and a path
quoted inside a code fence is indistinguishable from a citation.

This module does one pass over the lines, tracks fence state properly, and hands
the verifiers a structure to ask questions of.
"""

from __future__ import annotations

from dataclasses import dataclass, field

__all__ = [
    "Line",
    "Section",
    "MarkdownDoc",
    "parse_markdown",
    "normalize_heading",
    "split_sentences",
]

# Trailing tokens whose full stop does not end a sentence.
_ABBREVIATIONS = frozenset(
    {
        "e.g", "i.e", "etc", "vs", "cf", "al", "approx", "fig", "no", "resp",
        "ca", "viz", "dr", "mr", "mrs", "ms", "prof", "inc", "ltd", "co",
        "jan", "feb", "mar", "apr", "jun", "jul", "aug", "sep", "sept", "oct",
        "nov", "dec",
    }
)
# What a real sentence may start with, once the boundary punctuation is passed.
_SENTENCE_OPENERS = "`*_\"'([#-"

# Characters that can open/close a fenced block (CommonMark).
_FENCE_CHARS = ("`", "~")
_MAX_HEADING_INDENT = 3


def normalize_heading(text: str) -> str:
    """Fold a heading to a comparable key: case, spacing, and trailing punctuation."""
    cleaned = (text or "").strip().strip("#").strip()
    cleaned = cleaned.replace("*", "").replace("_", "").replace("`", "")
    cleaned = cleaned.rstrip(":.").strip()
    return " ".join(cleaned.split()).casefold()


@dataclass(frozen=True)
class Line:
    number: int  # 1-indexed
    text: str
    in_fence: bool
    is_fence_marker: bool = False

    @property
    def is_prose(self) -> bool:
        return not self.in_fence and not self.is_fence_marker


@dataclass
class Section:
    level: int  # 0 for the implicit preamble before the first heading
    title: str  # raw heading text
    key: str  # normalized heading, for lookup
    start: int  # 1-indexed line of the heading itself (or 1 for the preamble)
    lines: list[Line] = field(default_factory=list)  # body lines, heading excluded

    @property
    def end(self) -> int:
        return self.lines[-1].number if self.lines else self.start

    @property
    def text(self) -> str:
        """Body including the heading line, as written."""
        body = "\n".join(line.text for line in self.lines)
        if not self.level:
            return body
        head = ("#" * self.level + " " + self.title).rstrip()
        return (head + "\n" + body).strip("\n")

    @property
    def prose(self) -> str:
        """Body with fenced code blocks removed — what a claim can be read from."""
        return "\n".join(line.text for line in self.lines if line.is_prose)


def _is_boundary(text: str, pos: int) -> bool:
    """Does the ``.``/``!``/``?`` at ``pos`` actually end a sentence?

    ``re.split(r"(?<=[.!?])\\s+", ...)`` said yes to "See e.g. the docs" and to
    every line of a code block. These are the cases that matter in practice:
    abbreviations, initials, decimals, and a following lowercase continuation.
    """
    char = text[pos]
    if char in "!?":
        return True
    # A decimal point or a version number: "2.3.1", "0.5 seconds".
    if pos and text[pos - 1].isdigit():
        after = pos + 1
        while after < len(text) and text[after] == " ":
            after += 1
        if after < len(text) and text[after].isdigit():
            return False
    # Preceding word: abbreviation or a single-letter initial.
    start = pos
    while start and (text[start - 1].isalnum() or text[start - 1] == "."):
        start -= 1
    word = text[start:pos].casefold().strip(".")
    if word in _ABBREVIATIONS:
        return False
    if len(word) == 1 and word.isalpha():
        return False
    # A continuation in lowercase is a mid-sentence dot, not a boundary.
    after = pos + 1
    while after < len(text) and text[after] in " \t":
        after += 1
    if after >= len(text):
        return True
    nxt = text[after]
    return nxt.isupper() or nxt.isdigit() or nxt in _SENTENCE_OPENERS


def split_sentences(text: str) -> list[str]:
    """Sentence-split a single prose block. Callers strip code fences first."""
    body = " ".join((text or "").split())
    if not body:
        return []
    out: list[str] = []
    start = 0
    for pos, char in enumerate(body):
        if char not in ".!?":
            continue
        if pos + 1 < len(body) and body[pos + 1] not in " \t":
            continue
        if not _is_boundary(body, pos):
            continue
        chunk = body[start : pos + 1].strip()
        if chunk:
            out.append(chunk)
        start = pos + 1
    tail = body[start:].strip()
    if tail:
        out.append(tail)
    return out


def _fence_open(stripped: str) -> tuple[str, int] | None:
    """Return (char, run length) if this line opens a fence, else None."""
    if not stripped:
        return None
    ch = stripped[0]
    if ch not in _FENCE_CHARS:
        return None
    run = len(stripped) - len(stripped.lstrip(ch))
    if run < 3:
        return None
    info = stripped[run:]
    # A backtick fence's info string may not contain a backtick.
    if ch == "`" and "`" in info:
        return None
    return ch, run


def _fence_close(stripped: str, char: str, length: int) -> bool:
    if not stripped or stripped[0] != char:
        return False
    run = len(stripped) - len(stripped.lstrip(char))
    # A closing fence is at least as long as the opener and carries no info string.
    return run >= length and not stripped[run:].strip()


def _heading(raw: str) -> tuple[int, str] | None:
    """Parse an ATX heading, honouring the 3-space indent limit."""
    indent = len(raw) - len(raw.lstrip(" "))
    if indent > _MAX_HEADING_INDENT:
        return None
    stripped = raw.strip()
    if not stripped.startswith("#"):
        return None
    level = len(stripped) - len(stripped.lstrip("#"))
    if not 1 <= level <= 6:
        return None
    rest = stripped[level:]
    # "#Heading" is not a heading; "###" alone is an empty one.
    if rest and rest[0] not in " \t":
        return None
    title = rest.strip().rstrip("#").strip()
    return level, title


def _bold_heading(raw: str) -> str | None:
    """``**Open Questions**`` on a line of its own — a heading in all but syntax.

    Models emit these often enough that treating them as body text produces
    false "section is missing" violations.
    """
    stripped = raw.strip()
    if len(stripped) < 5 or not stripped.startswith("**") or not stripped.endswith("**"):
        return None
    inner = stripped[2:-2].strip().rstrip(":")
    if not inner or "**" in inner or len(inner) > 60:
        return None
    return inner


def _is_block_start(stripped: str) -> bool:
    """A heading, bullet, numbered item, quote, or table row starts its own block."""
    if stripped[0] in "#>|":
        return True
    if stripped[0] in "-*+" and len(stripped) > 1 and stripped[1] in " \t":
        return True
    digits = 0
    while digits < len(stripped) and stripped[digits].isdigit():
        digits += 1
    return bool(
        digits
        and digits < len(stripped) - 1
        and stripped[digits] in ".)"
        and stripped[digits + 1] in " \t"
    )


def _setext_level(raw: str) -> int | None:
    """``===`` underline is h1, ``---`` is h2 — models emit these occasionally."""
    stripped = raw.strip()
    if len(stripped) < 2:
        return None
    if stripped == "=" * len(stripped):
        return 1
    if stripped == "-" * len(stripped):
        return 2
    return None


@dataclass
class MarkdownDoc:
    lines: list[Line] = field(default_factory=list)
    sections: list[Section] = field(default_factory=list)

    @property
    def prose(self) -> str:
        """Whole document minus fenced code — safe ground for phrase checks."""
        return "\n".join(line.text for line in self.lines if line.is_prose)

    def prose_blocks(self) -> list[tuple[int, str]]:
        """``(line number, text)`` for each prose paragraph or list item.

        Fenced code never appears here, and a bullet is its own block, so a
        claim extracted from one cannot span two unrelated statements.
        """
        blocks: list[tuple[int, str]] = []
        current: list[str] = []
        current_line = 0

        def flush() -> None:
            nonlocal current, current_line
            joined = " ".join(" ".join(current).split())
            if joined:
                blocks.append((current_line, joined))
            current = []
            current_line = 0

        for line in self.lines:
            if not line.is_prose:
                flush()
                continue
            stripped = line.text.strip()
            if not stripped:
                flush()
                continue
            if _is_block_start(stripped):
                flush()
                current_line = line.number
                current.append(stripped)
                continue
            if not current:
                current_line = line.number
            current.append(stripped)
        flush()
        return blocks

    def section(self, *titles: str) -> Section | None:
        """First section whose heading matches any of ``titles`` (case/punctuation-insensitive)."""
        wanted = {normalize_heading(t) for t in titles}
        for section in self.sections:
            if section.level and section.key in wanted:
                return section
        return None

    def has_section(self, *titles: str) -> bool:
        return self.section(*titles) is not None

    def section_at(self, line_number: int) -> Section | None:
        found: Section | None = None
        for section in self.sections:
            if section.start <= line_number:
                found = section
            else:
                break
        return found

    def line(self, number: int) -> Line | None:
        idx = number - 1
        if 0 <= idx < len(self.lines):
            return self.lines[idx]
        return None


def parse_markdown(text: str) -> MarkdownDoc:
    raw_lines = (text or "").split("\n")
    lines: list[Line] = []
    sections: list[Section] = [Section(level=0, title="", key="", start=1)]

    fence: tuple[str, int] | None = None
    for idx, raw in enumerate(raw_lines):
        number = idx + 1
        stripped = raw.strip()

        if fence is not None:
            if _fence_close(stripped, fence[0], fence[1]):
                fence = None
                line = Line(number, raw, in_fence=False, is_fence_marker=True)
            else:
                line = Line(number, raw, in_fence=True)
            lines.append(line)
            sections[-1].lines.append(line)
            continue

        opened = _fence_open(stripped)
        if opened is not None:
            fence = opened
            line = Line(number, raw, in_fence=False, is_fence_marker=True)
            lines.append(line)
            sections[-1].lines.append(line)
            continue

        parsed = _heading(raw)
        if parsed is not None:
            level, title = parsed
            lines.append(Line(number, raw, in_fence=False))
            sections.append(
                Section(level=level, title=title, key=normalize_heading(title), start=number)
            )
            continue

        bold = _bold_heading(raw)
        if bold is not None:
            lines.append(Line(number, raw, in_fence=False))
            sections.append(
                Section(level=6, title=bold, key=normalize_heading(bold), start=number)
            )
            continue

        setext = _setext_level(raw)
        if (
            setext is not None
            and sections[-1].lines
            and sections[-1].lines[-1].is_prose
            and sections[-1].lines[-1].text.strip()
        ):
            title_line = sections[-1].lines.pop()
            lines.append(Line(number, raw, in_fence=False))
            sections.append(
                Section(
                    level=setext,
                    title=title_line.text.strip(),
                    key=normalize_heading(title_line.text),
                    start=title_line.number,
                )
            )
            continue

        line = Line(number, raw, in_fence=False)
        lines.append(line)
        sections[-1].lines.append(line)

    if sections and sections[0].level == 0 and not sections[0].lines:
        sections.pop(0)
    return MarkdownDoc(lines=lines, sections=sections)
