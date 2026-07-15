"""Optional precise-reference ingest (SCIP-compatible JSON export).

Binary SCIP protobuf indexes are not parsed in-process. Export with the SCIP CLI
or emit `.prism/precise_refs.json` / `index.scip.json` using this schema:

```json
{
  "references": [
    {
      "from_path": "app/service.py",
      "from_symbol": "UserService.login",
      "to_path": "app/models/user.py",
      "to_symbol": "User.save",
      "edge_type": "calls",
      "confidence": 0.99
    }
  ]
}
```
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.core.enums import EdgeConfidence, EdgeType
from app.core.logging import get_logger
from app.intelligence.hashing import edge_id

logger = get_logger(__name__)

_CANDIDATE_NAMES = (
    ".prism/precise_refs.json",
    "index.scip.json",
    "scip-index.json",
    ".scip.json",
)


def discover_precise_ref_paths(root: Path) -> list[Path]:
    found: list[Path] = []
    for name in _CANDIDATE_NAMES:
        candidate = root / name
        if candidate.is_file():
            found.append(candidate)
    return found


def load_precise_references(path: Path) -> list[dict[str, Any]]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("scip.precise_refs_load_failed", path=str(path), error=str(exc))
        return []
    if isinstance(data, list):
        return [row for row in data if isinstance(row, dict)]
    if isinstance(data, dict):
        refs = data.get("references") or data.get("edges") or []
        return [row for row in refs if isinstance(row, dict)]
    return []


def build_precise_edges(
    *,
    references: list[dict[str, Any]],
    symbols_by_file: dict[str, list[dict[str, Any]]],
) -> list[dict[str, Any]]:
    """Map precise refs onto existing symbol IDs; emit extracted high-confidence edges."""
    by_qname: dict[str, list[dict[str, Any]]] = {}
    by_path_name: dict[tuple[str, str], dict[str, Any]] = {}
    for path, syms in symbols_by_file.items():
        for sym in syms:
            by_qname.setdefault(sym["qualified_name"], []).append(sym)
            by_path_name[(path, sym["name"])] = sym
            by_path_name[(path, sym["qualified_name"])] = sym

    edges: list[dict[str, Any]] = []
    seen: set[str] = set()

    def resolve(path: str | None, symbol: str | None) -> str | None:
        if not symbol:
            return None
        if path:
            hit = by_path_name.get((path, symbol))
            if hit:
                return hit["symbol_id"]
        matches = by_qname.get(symbol) or []
        if len(matches) == 1:
            return matches[0]["symbol_id"]
        # Unique short name across project
        name_matches = [
            s for syms in symbols_by_file.values() for s in syms if s.get("name") == symbol
        ]
        if len(name_matches) == 1:
            return name_matches[0]["symbol_id"]
        return None

    for row in references:
        from_sid = resolve(row.get("from_path"), row.get("from_symbol"))
        to_sid = resolve(row.get("to_path"), row.get("to_symbol"))
        if not from_sid:
            continue
        edge_type = str(row.get("edge_type") or EdgeType.USES).lower()
        if edge_type not in {e.value for e in EdgeType}:
            edge_type = EdgeType.USES.value
        target_key = to_sid or str(row.get("to_symbol") or "")
        if not target_key:
            continue
        eid = edge_id(from_sid, target_key, edge_type)
        if eid in seen:
            continue
        seen.add(eid)
        confidence = float(row.get("confidence") or 0.99)
        edge: dict[str, Any] = {
            "edge_id": eid,
            "from_symbol_id": from_sid,
            "edge_type": edge_type,
            "confidence": min(1.0, max(0.0, confidence)),
            "confidence_label": EdgeConfidence.EXTRACTED.value,
        }
        if to_sid:
            edge["to_symbol_id"] = to_sid
        else:
            edge["to_qualified_name"] = row.get("to_symbol")
        edges.append(edge)

    logger.info("scip.precise_edges_built", count=len(edges), input_refs=len(references))
    return edges


def load_precise_edges_for_root(
    root: Path | str | None,
    *,
    symbols_by_file: dict[str, list[dict[str, Any]]],
) -> list[dict[str, Any]]:
    if not root:
        return []
    root_path = Path(root)
    if not root_path.is_dir():
        return []
    refs: list[dict[str, Any]] = []
    for path in discover_precise_ref_paths(root_path):
        refs.extend(load_precise_references(path))
    if not refs:
        return []
    return build_precise_edges(references=refs, symbols_by_file=symbols_by_file)
