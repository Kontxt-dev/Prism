"""Cross-file import resolution: class-level USES edges across modules."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class ParsedImportRef:
    raw: str
    module_stem: str | None = None
    imported_names: list[str] = field(default_factory=list)
    is_relative: bool = False


def parse_python_import(raw: str) -> ParsedImportRef:
    ref = ParsedImportRef(raw=raw)
    m = re.match(r"from\s+(\.+)?([\w.]+)?\s+import\s+(.+)", raw.strip())
    if m:
        ref.is_relative = bool(m.group(1))
        ref.module_stem = (m.group(2) or "").split(".")[-1] or None
        names_part = m.group(3)
        for part in names_part.split(","):
            name = part.strip().split(" as ")[0].strip()
            if name and name != "*":
                ref.imported_names.append(name)
        return ref
    m2 = re.match(r"import\s+(.+)", raw.strip())
    if m2:
        for part in m2.group(1).split(","):
            mod = part.strip().split(" as ")[0].strip().lstrip(".")
            ref.imported_names.append(mod.split(".")[-1])
    return ref


def resolve_cross_file_uses(
    *,
    project_id: str,
    file_paths: list[str],
    symbols_by_file: dict[str, list[dict]],
    imports_by_file: dict[str, list[str]],
    symbol_id_fn,
    edge_id_fn,
) -> list[dict]:
    """
    Build class-level USES edges from `from module import Name` across files.
    symbols_by_file: path -> list of symbol dicts with qualified_name, kind, symbol_id
    """
    stem_to_entities: dict[str, dict[str, str]] = {}
    for path, syms in symbols_by_file.items():
        stem = Path(path).stem
        for sym in syms:
            if sym.get("kind") in {"class", "function", "method", "interface"}:
                stem_to_entities.setdefault(stem, {})[sym["name"]] = sym["symbol_id"]
                stem_to_entities[stem][sym["qualified_name"]] = sym["symbol_id"]

    edges: list[dict] = []
    seen: set[str] = set()

    for path, import_lines in imports_by_file.items():
        local_class_ids = [
            s["symbol_id"]
            for s in symbols_by_file.get(path, [])
            if s.get("kind") in {"class", "function", "method"}
        ]
        if not local_class_ids:
            continue

        for raw in import_lines:
            ref = parse_python_import(raw)
            if not ref.module_stem or ref.module_stem not in stem_to_entities:
                continue
            target_map = stem_to_entities[ref.module_stem]
            for name in ref.imported_names:
                tgt_sid = target_map.get(name)
                if not tgt_sid:
                    continue
                for src_sid in local_class_ids:
                    eid = edge_id_fn(src_sid, tgt_sid, "uses")
                    if eid in seen:
                        continue
                    seen.add(eid)
                    edges.append(
                        {
                            "edge_id": eid,
                            "from_symbol_id": src_sid,
                            "to_symbol_id": tgt_sid,
                            "to_qualified_name": name,
                            "edge_type": "uses",
                            "confidence": 0.8,
                            "confidence_label": "inferred",
                        }
                    )
    return edges


def resolve_js_cross_file(
    *,
    symbols_by_file: dict[str, list[dict]],
    imports_by_file: dict[str, list[str]],
    edge_id_fn,
) -> list[dict]:
    """Resolve JS/TS import paths to local file stems."""
    stem_to_entities: dict[str, dict[str, str]] = {}
    for path, syms in symbols_by_file.items():
        stem = Path(path).stem
        for sym in syms:
            if sym.get("kind") in {"class", "function", "method"}:
                stem_to_entities.setdefault(stem, {})[sym["name"]] = sym["symbol_id"]

    edges: list[dict] = []
    seen: set[str] = set()

    for path, import_lines in imports_by_file.items():
        local_ids = [s["symbol_id"] for s in symbols_by_file.get(path, []) if s.get("kind") != "module"]
        if not local_ids:
            continue
        for raw in import_lines:
            m = re.search(r"from\s+['\"]([^'\"]+)['\"]", raw)
            if not m:
                continue
            mod_path = m.group(1).lstrip("./").split("/")[-1].replace(".js", "").replace(".ts", "")
            if mod_path not in stem_to_entities:
                continue
            for tgt_sid in stem_to_entities[mod_path].values():
                for src_sid in local_ids:
                    eid = edge_id_fn(src_sid, tgt_sid, "uses")
                    if eid in seen:
                        continue
                    seen.add(eid)
                    edges.append(
                        {
                            "edge_id": eid,
                            "from_symbol_id": src_sid,
                            "to_symbol_id": tgt_sid,
                            "edge_type": "uses",
                            "confidence": 0.75,
                            "confidence_label": "inferred",
                        }
                    )
    return edges
