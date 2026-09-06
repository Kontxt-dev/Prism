"""Section-level checks for enhance-prompt canvases (not Q&A claim splitting).

Structure comes from :mod:`app.intelligence.markdown_doc` and citations from
:mod:`app.intelligence.citation_scan`. Both replace regexes that could not
survive real model output — see those modules for what specifically broke.

The remaining phrase checks ("already exists", manifest claims) run over
normalized prose with fenced code removed, so a phrase quoted inside a code
block no longer reads as a claim the canvas is making.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.intelligence.citation_scan import Citation, scan_citations
from app.intelligence.markdown_doc import MarkdownDoc, parse_markdown
from app.intelligence.task_kind import CHANGE_EXISTING, DEBUG, IMPLEMENT_NEW, is_non_code_path

_ROOT_CAUSE_TITLES = ("Root Cause", "Root Causes", "Root-Cause")
_OPEN_Q_TITLES = ("Open Questions", "Open Question", "Unknowns", "Unresolved Questions")
_FILES_TITLES = (
    "Files Likely Touched",
    "Files To Touch",
    "Files Likely Changed",
    "Files Touched",
    "Files",
)
_CONTEXT_TITLES = ("Context", "Retrieved Context", "Evidence", "Grounding")

# Phrases are matched against normalized prose (see ``_normalize``), so they must
# be written the way normalization leaves them: lowercase, punctuation collapsed.
_ALREADY_EXISTS_PHRASES = (
    "already exists",
    "already implemented",
    "already present",
    "currently implemented",
    "existing implementation of this feature",
    "the feature is in",
    "the feature lives in",
    "the api is in",
    "the api lives in",
    "the endpoint is in",
    "the endpoint lives in",
)
_MANIFEST_CLAIM_PHRASES = (
    "already includes",
    "already has",
    "already installed",
    "already depends on",
    "is already a dependency",
    "is in the dependencies",
    "is already available as a dependency",
)
# A path the canvas is proposing to create, not claiming to have read.
_PROPOSAL_PHRASES = (
    "proposed",
    "propose",
    "new file",
    "new files",
    "new to create",
    "to create",
    "create new",
    "will be created",
    "does not exist yet",
    "doesn t exist yet",
    "to be added",
    "new module",
)

_ANALOG_CHANNELS = frozenset(
    {
        "read_file",
        "scaffold_analog",
        "scaffold_seam",
        "scaffold_manifest",
        "manifest",
        "scaffold_shared",
        "scaffold_docs",
        "scaffold_listing",
    }
)


def _normalize(text: str) -> str:
    """Casefold and flatten punctuation so phrase lookups are word-boundary safe."""
    out = []
    for ch in (text or "").casefold():
        out.append(ch if ch.isalnum() else " ")
    return " " + " ".join("".join(out).split()) + " "


_ALREADY_EXISTS_KEYS = tuple(_normalize(p) for p in _ALREADY_EXISTS_PHRASES)
_MANIFEST_CLAIM_KEYS = tuple(_normalize(p) for p in _MANIFEST_CLAIM_PHRASES)
_PROPOSAL_KEYS = tuple(_normalize(p) for p in _PROPOSAL_PHRASES)


def _contains_any(normalized: str, keys: tuple[str, ...]) -> bool:
    return any(key in normalized for key in keys)


@dataclass
class CanvasVerification:
    ok: bool
    violations: list[str] = field(default_factory=list)
    stripped: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "violations": self.violations,
            "stripped": self.stripped,
            "status": "verified_complete" if self.ok else "canvas_violations",
        }


def _content_paths(symbols: list[dict[str, Any]]) -> set[str]:
    out: set[str] = set()
    for row in symbols or []:
        path = str(row.get("file_path") or "").replace("\\", "/")
        if not path or is_non_code_path(path):
            continue
        channels = row.get("match_channels") or []
        code = (row.get("code") or row.get("chunk_text") or "").strip()
        is_content = "read_file" in channels or row.get("kind") == "file_read"
        if is_content and code:
            out.add(path)
            out.add(path.rsplit("/", 1)[-1])
        if any(
            c in channels
            for c in ("scaffold_seam", "scaffold_manifest", "manifest", "scaffold_docs")
        ):
            out.add(path)
            out.add(path.rsplit("/", 1)[-1])
    return out


def _analog_dirs(symbols: list[dict[str, Any]], listing_dirs: list[str] | None) -> set[str]:
    dirs: set[str] = set()
    for d in listing_dirs or []:
        if d:
            dirs.add(d.replace("\\", "/").rstrip("/"))
    for row in symbols or []:
        path = str(row.get("file_path") or "").replace("\\", "/")
        channels = row.get("match_channels") or []
        if "scaffold_listing" in channels and path:
            dirs.add(path.rstrip("/"))
        if path and "/" in path and any(
            c in channels for c in ("read_file", "scaffold_seam", "scaffold_shared")
        ):
            dirs.add(path.rsplit("/", 1)[0])
    return dirs


def _cited_paths(text: str) -> list[tuple[str, int | None, int | None]]:
    """Back-compat shim: paths only, fenced code excluded."""
    return [(c.path, c.start_line, c.end_line) for c in scan_citations(text)]


def _is_proposal(doc: MarkdownDoc, citation: Citation) -> bool:
    """Is this citation labelled as a file to create, near where it is written?

    The old check searched the whole canvas for the word "proposed", so a single
    occurrence anywhere excused every unopened path in the document. Proposal
    intent is local: it lives on the citation's own line, the list header just
    above it, or the section heading.
    """
    scopes = [citation.text]
    section = doc.section_at(citation.source_line)
    if section is not None:
        scopes.append(section.title)
        # The nearest non-empty prose line above, e.g. "New files to create:".
        for line in reversed(section.lines):
            if line.number >= citation.source_line or not line.is_prose:
                continue
            if line.text.strip():
                scopes.append(line.text)
                break
    return any(_contains_any(_normalize(scope), _PROPOSAL_KEYS) for scope in scopes)


def _has_manifest_span(symbols: list[dict[str, Any]]) -> bool:
    for row in symbols or []:
        channels = row.get("match_channels") or []
        path = str(row.get("file_path") or "").lower()
        if "scaffold_manifest" in channels or "manifest" in channels:
            return True
        base = path.rsplit("/", 1)[-1]
        if base in {
            "package.json",
            "requirements.txt",
            "pyproject.toml",
            "go.mod",
            "cargo.toml",
        }:
            return True
    return False


def verify_canvas(
    *,
    text: str,
    task_kind: str,
    symbols: list[dict[str, Any]] | None = None,
    listing_dirs: list[str] | None = None,
    seam_paths: list[str] | None = None,
    analog_present: bool | None = None,
    query: str | None = None,
) -> CanvasVerification:
    symbols = symbols or []
    violations: list[str] = []
    doc = parse_markdown(text or "")
    prose = _normalize(doc.prose)

    has_root_cause = doc.has_section(*_ROOT_CAUSE_TITLES)
    has_open_questions = doc.has_section(*_OPEN_Q_TITLES)

    if task_kind == IMPLEMENT_NEW and has_root_cause:
        violations.append("Root Cause must be omitted for new-feature canvases.")

    if task_kind == DEBUG and not has_root_cause and not has_open_questions:
        violations.append("Bug canvases need Root Cause or Open Questions.")

    if task_kind == IMPLEMENT_NEW and _contains_any(prose, _ALREADY_EXISTS_KEYS):
        from app.intelligence.subject_grounding import distinctive_tokens, subject_grounded

        task_query = (query or "").strip()
        if not task_query:
            task_section = doc.section(*("Task", "Tasks"))
            task_query = (task_section.text if task_section is not None else "").strip()
        tokens = distinctive_tokens(task_query)
        if not tokens or not subject_grounded(task_query, symbols):
            violations.append("Canvas claims the feature already exists.")

    allowed = _content_paths(symbols)
    analog_dirs = _analog_dirs(symbols, listing_dirs)
    for citation in scan_citations(doc):
        path = citation.path
        if is_non_code_path(path):
            continue
        if path in allowed or citation.basename in allowed:
            if task_kind == IMPLEMENT_NEW and not _path_has_analog_channel(symbols, path):
                violations.append(f"Analog citation is not from analog/seam/manifest: {path}")
            continue
        parent = citation.parent
        parent_is_analog = bool(parent) and any(
            parent == d or parent.startswith(d + "/") for d in analog_dirs
        )
        # Unopened paths are allowed only as locally labelled proposals next to a
        # listed analog dir.
        if parent_is_analog and _is_proposal(doc, citation):
            continue
        violations.append(f"Cited existing path not in retrieved content: {path}")

    has_analog = analog_present
    if has_analog is None:
        has_analog = any(
            "read_file" in (row.get("match_channels") or [])
            or row.get("kind") == "file_read"
            or "scaffold_shared" in (row.get("match_channels") or [])
            for row in symbols
        )
    has_seam = bool(seam_paths) or any(
        "scaffold_seam" in (row.get("match_channels") or []) for row in symbols
    )
    if task_kind == IMPLEMENT_NEW and not has_analog and not has_seam and not has_open_questions:
        violations.append("Missing analog and registration seam — Open Questions is required.")

    if _contains_any(prose, _MANIFEST_CLAIM_KEYS) and not _has_manifest_span(symbols):
        violations.append("Library/manifest claim without a retrieved manifest.")

    if task_kind in {CHANGE_EXISTING, DEBUG}:
        section = doc.section(*_FILES_TITLES)
        if section is not None:
            for citation in scan_citations(section):
                if is_non_code_path(citation.path):
                    continue
                if citation.path in allowed or citation.basename in allowed:
                    continue
                if _is_proposal(doc, citation):
                    continue
                violations.append(
                    f"Files Likely Touched includes unopened path: {citation.path}"
                )

    return CanvasVerification(ok=not violations, violations=violations)


def listing_dirs_from_context(context_data: dict[str, Any] | None) -> list[str]:
    """Analog/listing directories from retrieved context — not auto-read file paths."""
    dirs: list[str] = []
    data = context_data or {}
    for row in data.get("symbols") or []:
        path = str(row.get("file_path") or "").replace("\\", "/").rstrip("/")
        if not path:
            continue
        channels = row.get("match_channels") or []
        if "scaffold_listing" in channels:
            dirs.append(path)
            continue
        if "/" in path and (
            "read_file" in channels
            or row.get("kind") == "file_read"
            or "scaffold_seam" in channels
            or "scaffold_shared" in channels
        ):
            dirs.append(path.rsplit("/", 1)[0])
    return list(dict.fromkeys(dirs))


def _path_has_analog_channel(symbols: list[dict[str, Any]], path: str) -> bool:
    needle = path.replace("\\", "/")
    base = needle.rsplit("/", 1)[-1]
    for row in symbols or []:
        p = str(row.get("file_path") or "").replace("\\", "/")
        if p != needle and p.rsplit("/", 1)[-1] != base and not p.endswith("/" + needle):
            continue
        channels = set(row.get("match_channels") or [])
        if channels & _ANALOG_CHANNELS or row.get("kind") == "file_read":
            return True
    return False


def strip_canvas(draft: str, task: str, violations: list[str]) -> str:
    """Keep Task plus grounded Context plus Open Questions when verification still fails."""
    task_line = (task or "").strip() or "Complete the user's request using only retrieved evidence."
    ctx = ""
    section = parse_markdown(draft or "").section(*_CONTEXT_TITLES)
    if section is not None:
        body = section.text.strip()
        if body:
            ctx = body + "\n\n"
    q_items = "\n".join(f"- {v}" for v in violations[:8]) or "- Evidence was too thin to compose a full brief."
    return (
        f"## Task\n{task_line}\n\n"
        f"{ctx}"
        "## Open Questions\n"
        f"{q_items}\n"
    )


def should_persist_canvas_partial(*, cancelled: bool, verified_ok: bool) -> bool:
    """Cancelled or unverified canvas text must not be saved as the brief."""
    if cancelled:
        return False
    return bool(verified_ok)


def apply_canvas_edits(canvas: str, edits: list[dict[str, Any]]) -> str:
    text = canvas or ""
    for edit in edits or []:
        find = edit.get("find") or ""
        replace = edit.get("replace") or ""
        if not find:
            continue
        text = text.replace(find, replace, 1)
    return text
