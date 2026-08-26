"""Project-scoped Zoekt repository naming helpers."""

from __future__ import annotations

import json
import re
from pathlib import Path

_UUID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)


def zoekt_repo_name(project_id: str) -> str:
    """Canonical Zoekt repo name for a Prism project index."""
    return f"prism-{project_id}"


def zoekt_repo_filter(project_id: str) -> str:
    """Zoekt query clause that restricts matches to one project's index."""
    return f"repo:^{zoekt_repo_name(project_id)}$"


def zoekt_repo_filter_candidates(
    project_id: str,
    *,
    extra_names: list[str] | None = None,
) -> list[str]:
    """Ordered Zoekt repo filters: canonical, bare UUID, then legacy basenames."""
    seen: set[str] = set()
    out: list[str] = []

    def _add(name: str) -> None:
        n = (name or "").strip()
        if not n or n in seen:
            return
        # Reject path separators / wildcards in repo names.
        if any(ch in n for ch in ("/", "\\", " ", ":", "^", "$")):
            return
        seen.add(n)
        out.append(f"repo:^{n}$")

    _add(zoekt_repo_name(project_id))
    _add(project_id)
    for name in extra_names or []:
        _add(name)
    return out


def write_zoekt_project_name(root_path: str | Path, project_id: str) -> Path:
    """Write ``.prism/zoekt-name`` so the indexer always uses ``prism-{project_id}``.

    Also records the directory basename as a legacy alias for already-indexed shards.
    """
    root = Path(root_path)
    prism_dir = root / ".prism"
    prism_dir.mkdir(parents=True, exist_ok=True)
    canonical = zoekt_repo_name(str(project_id))
    (prism_dir / "zoekt-name").write_text(canonical + "\n", encoding="utf-8")

    aliases: list[str] = []
    base = root.name.strip()
    if base and base != canonical and base != str(project_id) and not _UUID_RE.match(base):
        aliases.append(base)
    meta = {"canonical": canonical, "legacy_basenames": aliases}
    (prism_dir / "zoekt-aliases.json").write_text(
        json.dumps(meta, indent=2) + "\n", encoding="utf-8"
    )
    return prism_dir / "zoekt-name"


def load_zoekt_legacy_basenames(project_id: str, *, root_path: str | Path | None = None) -> list[str]:
    """Load legacy Zoekt shard basenames for query fallbacks."""
    names: list[str] = []
    seen: set[str] = set()

    def _extend(values: list[str]) -> None:
        for v in values:
            n = (v or "").strip()
            if not n or n in seen:
                continue
            seen.add(n)
            names.append(n)

    roots: list[Path] = []
    if root_path:
        roots.append(Path(root_path))
    # Parse-cache sidecar written during structural index.
    roots.append(Path("/data/parse-cache") / str(project_id))

    for base in roots:
        meta_path = base / ".prism" / "zoekt-aliases.json"
        if not meta_path.is_file():
            meta_path = base / "zoekt_aliases.json"
        if not meta_path.is_file():
            continue
        try:
            data = json.loads(meta_path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if isinstance(data, dict):
            legacy = data.get("legacy_basenames") or []
            if isinstance(legacy, list):
                _extend([str(x) for x in legacy])
        break
    return names


def persist_zoekt_aliases_cache(project_id: str, root_path: str | Path) -> None:
    """Copy alias metadata into parse-cache so QueryService can load it without root_path."""
    root = Path(root_path)
    src = root / ".prism" / "zoekt-aliases.json"
    if not src.is_file():
        write_zoekt_project_name(root, project_id)
    cache_dir = Path("/data/parse-cache") / str(project_id)
    try:
        cache_dir.mkdir(parents=True, exist_ok=True)
        dest = cache_dir / "zoekt_aliases.json"
        dest.write_text(src.read_text(encoding="utf-8"), encoding="utf-8")
    except OSError:
        # Local/dev without /data — best-effort only.
        return
