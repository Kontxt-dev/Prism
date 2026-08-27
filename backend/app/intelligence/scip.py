"""Optional precise-reference ingest (SCIP-compatible JSON export).

Accepts SCIP JSON or binary `index.scip` files.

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

import gzip
import json
from pathlib import Path
from typing import Any

from app.core.enums import EdgeConfidence, EdgeType
from app.core.logging import get_logger
from app.intelligence.hashing import edge_id
from app.intelligence.scip_pb2_loader import load_scip_pb2

logger = get_logger(__name__)

_CANDIDATE_NAMES = (
    ".prism/precise_refs.json",
    "index.scip.json",
    "scip-index.json",
    ".scip.json",
    "index.scip",
    "index.scip.gz",
)

_SCIP_ROLE_DEFINITION = 0x1
_SCIP_ROLE_IMPORT = 0x2
_SCIP_ROLE_WRITE = 0x4
_SCIP_ROLE_READ = 0x8


def discover_precise_ref_paths(root: Path) -> list[Path]:
    found: list[Path] = []
    for name in _CANDIDATE_NAMES:
        candidate = root / name
        if candidate.is_file():
            found.append(candidate)
    return found


def load_precise_references(path: Path) -> list[dict[str, Any]]:
    if path.suffix in {".scip", ".gz"} or path.name.endswith(".scip"):
        return _load_precise_binary_references(path)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("scip.precise_refs_load_failed", path=str(path), error=str(exc))
        return []
    if isinstance(data, list):
        return [row for row in data if isinstance(row, dict)]
    if isinstance(data, dict):
        if "documents" in data:
            return _scip_index_to_references(data)
        refs = data.get("references") or data.get("edges") or []
        return [row for row in refs if isinstance(row, dict)]
    return []


def _load_precise_binary_references(path: Path) -> list[dict[str, Any]]:
    try:
        payload = path.read_bytes()
        if path.suffix == ".gz":
            payload = gzip.decompress(payload)
    except OSError as exc:
        logger.warning("scip.precise_binary_load_failed", path=str(path), error=str(exc))
        return []
    try:
        scip_pb2 = load_scip_pb2()
        index = scip_pb2.Index()
        index.ParseFromString(payload)
    except Exception as exc:
        logger.warning("scip.precise_binary_parse_failed", path=str(path), error=str(exc))
        return []
    return _scip_index_proto_to_references(index)


def _scip_symbol_name(symbol: str | None) -> str | None:
    """Return a human display name; prefer the last descriptor identifier.

    Canonical SCIP identity must be preserved separately via the full
    ``scip_symbol`` string — never collapse package-qualified symbols to the
    short name when storing or matching edges.
    """
    if not symbol:
        return None
    if symbol.startswith("local "):
        return symbol.split(" ", 1)[1] or None
    import re

    # SCIP descriptors look like: `pkg manager version path/name.`
    # Keep the full symbol for identity; extract a display label only.
    matches = re.findall(r"[A-Za-z_][A-Za-z0-9_]*", symbol)
    if matches:
        return matches[-1]
    return symbol.strip() or None


def scip_canonical_id(symbol: str | None) -> str | None:
    """Preserve the full SCIP symbol string as the stable identity key."""
    if not symbol:
        return None
    text = symbol.strip()
    return text or None


def _scip_roles(role_value: Any) -> int:
    if isinstance(role_value, int):
        return role_value
    if isinstance(role_value, list):
        role_map = {
            "Definition": _SCIP_ROLE_DEFINITION,
            "Import": _SCIP_ROLE_IMPORT,
            "WriteAccess": _SCIP_ROLE_WRITE,
            "ReadAccess": _SCIP_ROLE_READ,
        }
        mask = 0
        for role in role_value:
            mask |= role_map.get(str(role), 0)
        return mask
    return 0


def _scip_index_to_references(index: dict[str, Any]) -> list[dict[str, Any]]:
    documents = index.get("documents") or []
    if not isinstance(documents, list):
        return []
    refs: list[dict[str, Any]] = []
    for doc in documents:
        if not isinstance(doc, dict):
            continue
        rel_path = str(doc.get("relative_path") or "")
        occurrences = doc.get("occurrences") or []
        if not rel_path or not isinstance(occurrences, list):
            continue
        definitions: list[dict[str, Any]] = []
        for occ in occurrences:
            if not isinstance(occ, dict):
                continue
            roles = _scip_roles(occ.get("symbol_roles"))
            if roles & _SCIP_ROLE_DEFINITION == 0:
                continue
            canonical = scip_canonical_id(occ.get("symbol"))
            name = _scip_symbol_name(occ.get("symbol"))
            if not canonical and not name:
                continue
            start_line, end_line = _json_occurrence_lines(occ)
            if start_line is None:
                continue
            definitions.append(
                {
                    "name": name or canonical,
                    "scip_symbol": canonical,
                    "start": start_line,
                    "end": end_line,
                }
            )
        definitions.sort(key=lambda item: (item["end"] - item["start"], item["start"]))

        for occ in occurrences:
            if not isinstance(occ, dict):
                continue
            roles = _scip_roles(occ.get("symbol_roles"))
            if roles & _SCIP_ROLE_DEFINITION:
                continue
            if roles & (_SCIP_ROLE_READ | _SCIP_ROLE_WRITE | _SCIP_ROLE_IMPORT) == 0:
                continue
            target_canonical = scip_canonical_id(occ.get("symbol"))
            target_name = _scip_symbol_name(occ.get("symbol"))
            if not target_canonical and not target_name:
                continue
            line, _ = _json_occurrence_lines(occ)
            if line is None:
                continue
            from_symbol: str | None = None
            from_canonical: str | None = None
            for definition in definitions:
                if definition["start"] <= line <= definition["end"]:
                    from_symbol = definition["name"]
                    from_canonical = definition.get("scip_symbol")
                    break
            if not from_symbol and not from_canonical:
                continue
            edge_type = "imports" if roles & _SCIP_ROLE_IMPORT else "uses"
            refs.append(
                {
                    "from_path": rel_path,
                    "from_symbol": from_canonical or from_symbol,
                    "from_display_name": from_symbol,
                    "to_symbol": target_canonical or target_name,
                    "to_display_name": target_name,
                    "edge_type": edge_type,
                    "confidence": 0.98,
                    "provenance": "compiler",
                }
            )
    return refs


def _json_occurrence_lines(occ: dict[str, Any]) -> tuple[int | None, int | None]:
    span = occ.get("range") or []
    if isinstance(span, list) and span:
        start_line = span[0] + 1 if len(span) >= 1 else None
        end_line = span[2] + 1 if len(span) >= 3 else start_line
        return start_line, end_line
    single = occ.get("single_line_range") or {}
    if isinstance(single, dict) and "line" in single:
        line = int(single.get("line") or 0)
        return line + 1, line + 1
    multi = occ.get("multi_line_range") or {}
    if isinstance(multi, dict) and "start_line" in multi:
        start_line = int(multi.get("start_line") or 0)
        end_line = int(multi.get("end_line") or start_line)
        return start_line + 1, end_line + 1
    return None, None


def _scip_index_proto_to_references(index: Any) -> list[dict[str, Any]]:
    refs: list[dict[str, Any]] = []
    for doc in getattr(index, "documents", []):
        rel_path = str(getattr(doc, "relative_path", "") or "")
        if not rel_path:
            continue
        occurrences = list(getattr(doc, "occurrences", []))
        definitions: list[dict[str, Any]] = []
        for occ in occurrences:
            roles = int(getattr(occ, "symbol_roles", 0))
            if roles & _SCIP_ROLE_DEFINITION == 0:
                continue
            raw_sym = getattr(occ, "symbol", None)
            canonical = scip_canonical_id(raw_sym)
            name = _scip_symbol_name(raw_sym)
            if not canonical and not name:
                continue
            start_line, end_line = _proto_occurrence_lines(occ)
            if start_line is None:
                continue
            definitions.append(
                {
                    "name": name or canonical,
                    "scip_symbol": canonical,
                    "start": start_line,
                    "end": end_line,
                }
            )
        definitions.sort(key=lambda item: (item["end"] - item["start"], item["start"]))

        for occ in occurrences:
            roles = int(getattr(occ, "symbol_roles", 0))
            if roles & _SCIP_ROLE_DEFINITION:
                continue
            if roles & (_SCIP_ROLE_READ | _SCIP_ROLE_WRITE | _SCIP_ROLE_IMPORT) == 0:
                continue
            raw_sym = getattr(occ, "symbol", None)
            target_canonical = scip_canonical_id(raw_sym)
            target_name = _scip_symbol_name(raw_sym)
            if not target_canonical and not target_name:
                continue
            line, _ = _proto_occurrence_lines(occ)
            if line is None:
                continue
            from_symbol: str | None = None
            from_canonical: str | None = None
            for definition in definitions:
                if definition["start"] <= line <= definition["end"]:
                    from_symbol = definition["name"]
                    from_canonical = definition.get("scip_symbol")
                    break
            if not from_symbol and not from_canonical:
                continue
            edge_type = "imports" if roles & _SCIP_ROLE_IMPORT else "uses"
            refs.append(
                {
                    "from_path": rel_path,
                    "from_symbol": from_canonical or from_symbol,
                    "from_display_name": from_symbol,
                    "to_symbol": target_canonical or target_name,
                    "to_display_name": target_name,
                    "edge_type": edge_type,
                    "confidence": 0.98,
                    "provenance": "compiler",
                }
            )
    return refs


def _proto_occurrence_lines(occ: Any) -> tuple[int | None, int | None]:
    span = list(getattr(occ, "range", []))
    if span:
        start_line = span[0] + 1 if len(span) >= 1 else None
        end_line = span[2] + 1 if len(span) >= 3 else start_line
        return start_line, end_line
    typed_range = None
    if hasattr(occ, "WhichOneof"):
        typed_range = occ.WhichOneof("typed_range")
    if typed_range == "single_line_range":
        line = int(getattr(occ.single_line_range, "line", 0))
        return line + 1, line + 1
    if typed_range == "multi_line_range":
        start_line = int(getattr(occ.multi_line_range, "start_line", 0))
        end_line = int(getattr(occ.multi_line_range, "end_line", start_line))
        return start_line + 1, end_line + 1
    return None, None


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
        # Prefer exact qualified / path matches before collapsing to short names.
        if path:
            hit = by_path_name.get((path, symbol))
            if hit:
                return hit["symbol_id"]
        matches = by_qname.get(symbol) or []
        if len(matches) == 1:
            return matches[0]["symbol_id"]
        display = _scip_symbol_name(symbol) if " " in symbol or "`" in symbol else symbol
        if path and display and display != symbol:
            hit = by_path_name.get((path, display))
            if hit:
                return hit["symbol_id"]
        # Unique short name across project
        name_matches = [
            s
            for syms in symbols_by_file.values()
            for s in syms
            if s.get("name") == symbol or s.get("name") == display
        ]
        if len(name_matches) == 1:
            return name_matches[0]["symbol_id"]
        return None

    for row in references:
        from_key = (
            row.get("from_symbol")
            or row.get("from_display_name")
            or row.get("from_display_name")
        )
        to_key = (
            row.get("to_symbol")
            or row.get("to_display_name")
            or row.get("to_display_name")
        )
        from_path = row.get("from_path") or row.get("from_path")
        to_path = row.get("to_path") or row.get("to_path")
        from_sid = resolve(from_path, from_key)
        to_sid = resolve(to_path, to_key)
        if not from_sid:
            # Retry with display-only identity when canonical SCIP string did not map.
            from_sid = resolve(
                from_path,
                row.get("from_display_name") or row.get("from_display_name"),
            )
        if not to_sid:
            to_sid = resolve(
                to_path,
                row.get("to_display_name") or row.get("to_display_name"),
            )
        if not from_sid:
            continue
        edge_type = str(
            row.get("edge_type") or row.get("edge_type") or EdgeType.USES
        ).lower()
        if edge_type not in {e.value for e in EdgeType}:
            edge_type = EdgeType.USES.value
        target_key = to_sid or str(to_key or "")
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
            "provenance": row.get("provenance") or "compiler",
            "from_scip_symbol": scip_canonical_id(row.get("from_symbol")),
            "to_scip_symbol": scip_canonical_id(row.get("to_symbol")),
        }
        if to_sid:
            edge["to_symbol_id"] = to_sid
        else:
            edge["to_qualified_name"] = to_key
        edges.append(edge)

    logger.info("scip.precise_edges_built", count=len(edges), input_refs=len(references))
    return edges


def load_precise_edges_for_root(
    root: Path | str | None,
    *,
    symbols_by_file: dict[str, list[dict[str, Any]]],
) -> list[dict[str, Any]]:
    payload = load_precise_index_for_root(root, symbols_by_file=symbols_by_file)
    return payload.get("edges") or []


def load_precise_index_for_root(
    root: Path | str | None,
    *,
    symbols_by_file: dict[str, list[dict[str, Any]]],
) -> dict[str, Any]:
    """Load SCIP/JSON precise index into first-class symbols, occurrences, and edges."""
    empty = {"precise_symbols": [], "precise_occurrences": [], "edges": [], "reference_count": 0}
    if not root:
        return empty
    root_path = Path(root)
    if not root_path.is_dir():
        return empty

    refs: list[dict[str, Any]] = []
    precise_symbols: list[dict[str, Any]] = []
    precise_occurrences: list[dict[str, Any]] = []
    for path in discover_precise_ref_paths(root_path):
        bundle = load_precise_bundle(path)
        refs.extend(bundle["references"])
        precise_symbols.extend(bundle["precise_symbols"])
        precise_occurrences.extend(bundle["precise_occurrences"])

    if not refs and not precise_symbols and not precise_occurrences:
        return empty

    edges = build_precise_edges(references=refs, symbols_by_file=symbols_by_file)
    mapped_symbols = _map_precise_symbols(precise_symbols, symbols_by_file=symbols_by_file)
    return {
        "precise_symbols": mapped_symbols,
        "precise_occurrences": precise_occurrences,
        "edges": edges,
        "reference_count": len(refs),
    }


def load_precise_bundle(path: Path) -> dict[str, Any]:
    """Parse one SCIP/JSON file into references + first-class precise rows."""
    if path.suffix in {".scip", ".gz"} or path.name.endswith(".scip"):
        return _load_precise_binary_bundle(path)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("scip.precise_refs_load_failed", path=str(path), error=str(exc))
        return {"references": [], "precise_symbols": [], "precise_occurrences": []}

    if isinstance(data, list):
        refs = [row for row in data if isinstance(row, dict)]
        return {"references": refs, "precise_symbols": [], "precise_occurrences": []}
    if isinstance(data, dict):
        if "documents" in data:
            return _scip_index_to_bundle(data)
        refs = data.get("references") or data.get("edges") or []
        return {
            "references": [row for row in refs if isinstance(row, dict)],
            "precise_symbols": [
                row for row in (data.get("precise_symbols") or data.get("symbols") or []) if isinstance(row, dict)
            ],
            "precise_occurrences": [
                row
                for row in (data.get("precise_occurrences") or data.get("occurrences") or [])
                if isinstance(row, dict)
            ],
        }
    return {"references": [], "precise_symbols": [], "precise_occurrences": []}


def _load_precise_binary_bundle(path: Path) -> dict[str, Any]:
    try:
        payload = path.read_bytes()
        if path.suffix == ".gz":
            payload = gzip.decompress(payload)
    except OSError as exc:
        logger.warning("scip.precise_binary_load_failed", path=str(path), error=str(exc))
        return {"references": [], "precise_symbols": [], "precise_occurrences": []}
    try:
        scip_pb2 = load_scip_pb2()
        index = scip_pb2.Index()
        index.ParseFromString(payload)
    except Exception as exc:
        logger.warning("scip.precise_binary_parse_failed", path=str(path), error=str(exc))
        return {"references": [], "precise_symbols": [], "precise_occurrences": []}
    return _scip_index_proto_to_bundle(index)


def _map_precise_symbols(
    precise_symbols: list[dict[str, Any]],
    *,
    symbols_by_file: dict[str, list[dict[str, Any]]],
) -> list[dict[str, Any]]:
    by_path_name: dict[tuple[str, str], str] = {}
    by_qname: dict[str, list[str]] = {}
    for path, syms in symbols_by_file.items():
        for sym in syms:
            by_path_name[(path, sym["name"])] = sym["symbol_id"]
            by_path_name[(path, sym["qualified_name"])] = sym["symbol_id"]
            by_qname.setdefault(sym["qualified_name"], []).append(sym["symbol_id"])

    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in precise_symbols:
        scip_symbol = str(row.get("scip_symbol") or row.get("symbol") or "").strip()
        if not scip_symbol or scip_symbol in seen:
            continue
        seen.add(scip_symbol)
        display = row.get("display_name") or _scip_symbol_name(scip_symbol)
        path = row.get("file_path")
        mapped = None
        if path and display:
            mapped = by_path_name.get((path, display))
        if not mapped and display:
            matches = by_qname.get(display) or []
            if len(matches) == 1:
                mapped = matches[0]
        out.append(
            {
                "scip_symbol": scip_symbol,
                "display_name": display,
                "kind": row.get("kind"),
                "package_name": row.get("package_name"),
                "file_path": path,
                "start_line": row.get("start_line"),
                "end_line": row.get("end_line"),
                "mapped_symbol_id": mapped,
                "tool_name": row.get("tool_name"),
            }
        )
    return out


def _scip_index_to_bundle(index: dict[str, Any]) -> dict[str, Any]:
    documents = index.get("documents") or []
    if not isinstance(documents, list):
        return {"references": [], "precise_symbols": [], "precise_occurrences": []}
    refs: list[dict[str, Any]] = []
    precise_symbols: list[dict[str, Any]] = []
    precise_occurrences: list[dict[str, Any]] = []
    for doc in documents:
        if not isinstance(doc, dict):
            continue
        rel_path = str(doc.get("relative_path") or "")
        occurrences = doc.get("occurrences") or []
        if not rel_path or not isinstance(occurrences, list):
            continue
        definitions: list[dict[str, Any]] = []
        for occ in occurrences:
            if not isinstance(occ, dict):
                continue
            roles = _scip_roles(occ.get("symbol_roles"))
            scip_symbol = str(occ.get("symbol") or "")
            name = _scip_symbol_name(scip_symbol)
            start_line, end_line = _json_occurrence_lines(occ)
            if start_line is None:
                continue
            precise_occurrences.append(
                {
                    "scip_symbol": scip_symbol,
                    "file_path": rel_path,
                    "start_line": start_line,
                    "end_line": end_line or start_line,
                    "roles": roles,
                    "is_definition": bool(roles & _SCIP_ROLE_DEFINITION),
                }
            )
            if roles & _SCIP_ROLE_DEFINITION == 0 or not name:
                continue
            definitions.append({"name": name, "start": start_line, "end": end_line or start_line})
            precise_symbols.append(
                {
                    "scip_symbol": scip_symbol,
                    "display_name": name,
                    "kind": "definition",
                    "file_path": rel_path,
                    "start_line": start_line,
                    "end_line": end_line or start_line,
                }
            )
        definitions.sort(key=lambda item: (item["end"] - item["start"], item["start"]))

        for occ in occurrences:
            if not isinstance(occ, dict):
                continue
            roles = _scip_roles(occ.get("symbol_roles"))
            if roles & _SCIP_ROLE_DEFINITION:
                continue
            if roles & (_SCIP_ROLE_READ | _SCIP_ROLE_WRITE | _SCIP_ROLE_IMPORT) == 0:
                continue
            target_name = _scip_symbol_name(occ.get("symbol"))
            if not target_name:
                continue
            line, _ = _json_occurrence_lines(occ)
            if line is None:
                continue
            from_symbol: str | None = None
            for definition in definitions:
                if definition["start"] <= line <= definition["end"]:
                    from_symbol = definition["name"]
                    break
            if not from_symbol:
                continue
            edge_type = "imports" if roles & _SCIP_ROLE_IMPORT else "uses"
            refs.append(
                {
                    "from_path": rel_path,
                    "from_symbol": from_symbol,
                    "to_symbol": target_name,
                    "edge_type": edge_type,
                    "confidence": 0.98,
                }
            )
    return {
        "references": refs,
        "precise_symbols": precise_symbols,
        "precise_occurrences": precise_occurrences,
    }


def _scip_index_proto_to_bundle(index: Any) -> dict[str, Any]:
    refs: list[dict[str, Any]] = []
    precise_symbols: list[dict[str, Any]] = []
    precise_occurrences: list[dict[str, Any]] = []
    for doc in getattr(index, "documents", []):
        rel_path = str(getattr(doc, "relative_path", "") or "")
        if not rel_path:
            continue
        occurrences = list(getattr(doc, "occurrences", []))
        definitions: list[dict[str, Any]] = []
        for occ in occurrences:
            roles = int(getattr(occ, "symbol_roles", 0))
            scip_symbol = str(getattr(occ, "symbol", "") or "")
            name = _scip_symbol_name(scip_symbol)
            start_line, end_line = _proto_occurrence_lines(occ)
            if start_line is None:
                continue
            precise_occurrences.append(
                {
                    "scip_symbol": scip_symbol,
                    "file_path": rel_path,
                    "start_line": start_line,
                    "end_line": end_line or start_line,
                    "roles": roles,
                    "is_definition": bool(roles & _SCIP_ROLE_DEFINITION),
                }
            )
            if roles & _SCIP_ROLE_DEFINITION == 0 or not name:
                continue
            definitions.append({"name": name, "start": start_line, "end": end_line or start_line})
            precise_symbols.append(
                {
                    "scip_symbol": scip_symbol,
                    "display_name": name,
                    "kind": "definition",
                    "file_path": rel_path,
                    "start_line": start_line,
                    "end_line": end_line or start_line,
                }
            )
        definitions.sort(key=lambda item: (item["end"] - item["start"], item["start"]))

        for occ in occurrences:
            roles = int(getattr(occ, "symbol_roles", 0))
            if roles & _SCIP_ROLE_DEFINITION:
                continue
            if roles & (_SCIP_ROLE_READ | _SCIP_ROLE_WRITE | _SCIP_ROLE_IMPORT) == 0:
                continue
            target_name = _scip_symbol_name(getattr(occ, "symbol", None))
            if not target_name:
                continue
            line, _ = _proto_occurrence_lines(occ)
            if line is None:
                continue
            from_symbol: str | None = None
            for definition in definitions:
                if definition["start"] <= line <= definition["end"]:
                    from_symbol = definition["name"]
                    break
            if not from_symbol:
                continue
            edge_type = "imports" if roles & _SCIP_ROLE_IMPORT else "uses"
            refs.append(
                {
                    "from_path": rel_path,
                    "from_symbol": from_symbol,
                    "to_symbol": target_name,
                    "edge_type": edge_type,
                    "confidence": 0.98,
                }
            )
    return {
        "references": refs,
        "precise_symbols": precise_symbols,
        "precise_occurrences": precise_occurrences,
    }


def auto_index_if_available(root: Path) -> Path | None:
    """Discover or generate a SCIP index. Missing toolchain keeps structural fallback."""
    existing = discover_precise_ref_paths(root)
    if existing:
        return existing[0]
    import shutil
    import subprocess

    scip_bin = shutil.which("scip")
    if not scip_bin:
        return None
    out_dir = root / ".prism"
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
        out_path = out_dir / "index.scip"
        subprocess.run(
            [scip_bin, "index", "--output", str(out_path)],
            cwd=str(root),
            check=False,
            timeout=120,
            capture_output=True,
        )
        if out_path.is_file():
            return out_path
    except Exception as exc:
        logger.warning("scip.auto_index_failed", error=str(exc))
    return None
