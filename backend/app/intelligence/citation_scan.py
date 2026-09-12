"""Citation extraction by scanning, not by regex.

``_MARKDOWN_PATH_RE`` matched ``[\\w./\\\\-]+\\.(go|py|ts|...)`` anywhere in the
text. That mis-fires in every direction:

* a path quoted inside a fenced code block counted as a citation, so evidence
  the model was *showing* became a claim it was *making*;
* a dotted module reference (``flask.sessions.py``) parsed as a file path;
* a sentence-final ``see app.py.`` swallowed the period;
* extensions outside the hardcoded list (``.yaml``, ``.toml``, ``.cfg``) were
  invisible, so citations to config files were never checked at all.

Here the text is walked once against the parsed markdown structure. Each
candidate token is validated by a predicate you can read, and each hit carries
where it came from — line, section, and whether it sat in code — so callers can
scope decisions locally instead of searching the whole document.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.intelligence.markdown_doc import MarkdownDoc, Section, parse_markdown

__all__ = [
    "Citation",
    "scan_citations",
    "looks_like_path",
    "CODE_EXTENSIONS",
]

# Characters that may appear inside a path token. ':' is excluded so the
# ``path:start-end`` suffix is parsed separately rather than glued on.
_PATH_CHARS = frozenset(
    "abcdefghijklmnopqrstuvwxyz"
    "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    "0123456789"
    "_./\\-+@~"
)
# Markdown decoration and punctuation wrapped around a path.
_TRIM_LEAD = "`*_'\"([{<,;:"
_TRIM_TRAIL = "`*_'\")]}>,;:.!?"

CODE_EXTENSIONS = frozenset(
    {
        # source
        "py", "pyi", "go", "rs", "java", "kt", "kts", "rb", "php", "cs", "swift",
        "c", "h", "cc", "cpp", "hpp", "cxx", "m", "mm", "scala", "clj", "ex", "exs",
        "ts", "tsx", "js", "jsx", "mjs", "cjs", "vue", "svelte", "dart", "lua", "pl",
        "r", "jl", "hs", "elm", "erl", "sql", "graphql", "gql", "proto", "sh", "bash",
        "zsh", "ps1", "bat", "cmd",
        # markup / style
        "html", "htm", "css", "scss", "sass", "less", "md", "mdx", "rst", "txt",
        # config
        "json", "jsonc", "yaml", "yml", "toml", "ini", "cfg", "conf", "env",
        "properties", "gradle", "lock", "mod", "sum", "tf", "tfvars",
    }
)
# Files that carry no extension but are unambiguously real paths.
_EXTENSIONLESS = frozenset(
    {
        "dockerfile", "makefile", "rakefile", "gemfile", "procfile", "justfile",
        "cmakelists.txt", "license", "readme", "codeowners",
    }
)
# Second-to-last segments that legitimately appear in a two-dot basename.
_COMPOUND_TAGS = frozenset(
    {
        "spec", "test", "tests", "d", "min", "config", "conf", "module", "stories",
        "story", "e2e", "int", "integration", "types", "schema", "gen", "pb",
        "generated", "local", "prod", "dev", "example", "sample", "tar",
    }
)


def looks_like_path(token: str) -> bool:
    """True when ``token`` reads as a file path rather than a dotted identifier."""
    if not token or len(token) > 512:
        return False
    if token.endswith(("/", "\\", ".", "-")):
        return False
    normalized = token.replace("\\", "/")
    if (
        token.startswith(("-", "."))
        and "/" not in normalized
        and not token.startswith(("./", "../"))
    ):
        # ".env" and ".gitignore" are real; "...", "-flag" are not. Dotted
        # directories (".github/workflows/ci.yml") are handled by the path rules.
        if token.count(".") != 1 or len(token) < 3:
            return False
    # An absolute path is fine; an interior blank segment ("a//b") is not.
    segments = normalized.lstrip("/").split("/")
    if any(not s for s in segments[:-1]):
        return False
    base = segments[-1]
    if not base:
        return False
    lowered = base.casefold()
    if lowered in _EXTENSIONLESS:
        return True
    if "." not in base:
        return False
    stem, _, ext = base.rpartition(".")
    if not stem or ext.casefold() not in CODE_EXTENSIONS:
        return False
    # "flask.sessions.py" is a module path, not a file — unless the extra segment
    # is a recognised compound tag ("api.spec.ts") or the token has a directory.
    if "/" not in normalized and stem.count(".") >= 1:
        tag = stem.rpartition(".")[2].casefold()
        if tag not in _COMPOUND_TAGS:
            return False
    return True


def _read_int(text: str, pos: int) -> tuple[int | None, int]:
    start = pos
    while pos < len(text) and text[pos].isdigit():
        pos += 1
    if pos == start or pos - start > 9:
        return None, start
    return int(text[start:pos]), pos


def _parse_colon_range(text: str, pos: int) -> tuple[int | None, int | None, int]:
    """Consume ``:12`` or ``:12-34`` at ``pos``."""
    if pos >= len(text) or text[pos] != ":":
        return None, None, pos
    start, after = _read_int(text, pos + 1)
    if start is None:
        return None, None, pos
    if after < len(text) and text[after] in "-–—":
        end, after_end = _read_int(text, after + 1)
        if end is not None:
            return start, end, after_end
    return start, start, after


def _parse_paren_range(text: str, pos: int) -> tuple[int | None, int | None, int]:
    """Consume `` (lines 12-34)`` / `` (line 12)`` / `` (12)`` after a path."""
    cursor = pos
    while cursor < len(text) and text[cursor] in " \t`*":
        cursor += 1
    if cursor >= len(text) or text[cursor] != "(":
        return None, None, pos
    cursor += 1
    while cursor < len(text) and text[cursor] == " ":
        cursor += 1
    for word in ("lines", "line", "l."):
        if text[cursor:].casefold().startswith(word):
            cursor += len(word)
            while cursor < len(text) and text[cursor] in " :":
                cursor += 1
            break
    start, cursor = _read_int(text, cursor)
    if start is None:
        return None, None, pos
    end = start
    if cursor < len(text) and text[cursor] in "-–—":
        parsed_end, after = _read_int(text, cursor + 1)
        if parsed_end is not None:
            end, cursor = parsed_end, after
    while cursor < len(text) and text[cursor] == " ":
        cursor += 1
    if cursor >= len(text) or text[cursor] != ")":
        return None, None, pos
    return start, end, cursor + 1


@dataclass(frozen=True)
class Citation:
    path: str  # forward-slash normalized
    start_line: int | None
    end_line: int | None
    source_line: int  # 1-indexed line in the document
    in_fence: bool
    section: str  # normalized heading key, "" for the preamble
    text: str  # the full source line, for local context checks

    @property
    def basename(self) -> str:
        return self.path.rsplit("/", 1)[-1]

    @property
    def parent(self) -> str:
        return self.path.rsplit("/", 1)[0] if "/" in self.path else ""


def _scan_line(text: str) -> list[tuple[str, int | None, int | None]]:
    out: list[tuple[str, int | None, int | None]] = []
    pos = 0
    length = len(text)
    while pos < length:
        if text[pos] not in _PATH_CHARS:
            pos += 1
            continue
        start = pos
        while pos < length and text[pos] in _PATH_CHARS:
            pos += 1
        raw = text[start:pos]
        # One-sided trims: '.' is trailing punctuation but also opens a dotfile.
        token = raw.lstrip(_TRIM_LEAD).rstrip(_TRIM_TRAIL)
        cursor = pos
        line_start, line_end, cursor = _parse_colon_range(text, cursor)
        if line_start is None:
            line_start, line_end, cursor = _parse_paren_range(text, cursor)
        if looks_like_path(token):
            out.append((token.replace("\\", "/"), line_start, line_end))
            pos = cursor
    return out


def scan_citations(
    source: str | MarkdownDoc | Section,
    *,
    include_fences: bool = False,
) -> list[Citation]:
    """Every path reference in ``source``, tagged with where it appeared.

    Fenced code is excluded by default: a path shown inside a code block is
    quoted evidence, not a claim about where something lives.
    """
    if isinstance(source, Section):
        section_key = source.key
        lines = source.lines
        doc = None
    else:
        doc = source if isinstance(source, MarkdownDoc) else parse_markdown(source)
        section_key = None
        lines = doc.lines

    out: list[Citation] = []
    seen: set[tuple[str, int | None, int | None, int]] = set()
    for line in lines:
        if line.is_fence_marker:
            continue
        if line.in_fence and not include_fences:
            continue
        key = section_key
        if key is None and doc is not None:
            section = doc.section_at(line.number)
            key = section.key if section else ""
        for path, start, end in _scan_line(line.text):
            dedupe = (path, start, end, line.number)
            if dedupe in seen:
                continue
            seen.add(dedupe)
            out.append(
                Citation(
                    path=path,
                    start_line=start,
                    end_line=end,
                    source_line=line.number,
                    in_fence=line.in_fence,
                    section=key or "",
                    text=line.text,
                )
            )
    return out
