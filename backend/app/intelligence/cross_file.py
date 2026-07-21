"""Cross-file import resolution: class-level USES edges across modules."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class ParsedImportRef:
    raw: str
    module_path: str | None = None
    module_stem: str | None = None
    imported_names: list[str] = field(default_factory=list)
    import_aliases: dict[str, str] = field(default_factory=dict)
    is_relative: bool = False
    relative_dots: int = 0


def module_lookup_keys(path: str) -> list[str]:
    """All dotted module aliases for a source file path."""
    normalized = path.replace("\\", "/")
    p = Path(normalized)
    stem = p.stem
    dir_parts = list(p.parts[:-1])
    keys = [stem]
    for i in range(len(dir_parts)):
        keys.append(".".join((*dir_parts[i:], stem)))
    return keys


def _build_module_index(symbols_by_file: dict[str, list[dict]]) -> dict[str, dict[str, str]]:
    index: dict[str, dict[str, str]] = {}
    for path, syms in symbols_by_file.items():
        for key in module_lookup_keys(path):
            bucket = index.setdefault(key, {})
            for sym in syms:
                if sym.get("kind") in {"class", "function", "method", "interface"}:
                    bucket[sym["name"]] = sym["symbol_id"]
                    bucket[sym["qualified_name"]] = sym["symbol_id"]
    return index


def _lookup_module(index: dict[str, dict[str, str]], module_path: str) -> dict[str, str] | None:
    if module_path in index:
        return index[module_path]
    parts = module_path.split(".")
    for i in range(1, len(parts)):
        candidate = ".".join(parts[i:])
        if candidate in index:
            return index[candidate]
    stem = parts[-1] if parts else ""
    if stem and stem in index:
        return index[stem]
    return None


def _resolve_python_module_path(ref: ParsedImportRef, current_path: str) -> str | None:
    if not ref.is_relative:
        return ref.module_path

    normalized = current_path.replace("\\", "/")
    dir_parts = list(Path(normalized).parts[:-1])
    trim = max(0, ref.relative_dots - 1)
    if trim:
        dir_parts = dir_parts[:-trim] if trim <= len(dir_parts) else []

    if ref.module_path:
        sub_parts = ref.module_path.split(".")
        combined = [*dir_parts, *sub_parts]
        return ".".join(combined) if combined else ref.module_path

    return ".".join(dir_parts) if dir_parts else None


def _local_importer_ids(symbols: list[dict]) -> list[str]:
    """Top-level classes/functions that typically consume imports."""
    ids: list[str] = []
    for sym in symbols:
        kind = sym.get("kind")
        qname = sym.get("qualified_name", "")
        if kind == "class":
            ids.append(sym["symbol_id"])
        elif kind == "function" and "." not in qname:
            ids.append(sym["symbol_id"])
    return ids


def parse_python_import(raw: str) -> ParsedImportRef:
    ref = ParsedImportRef(raw=raw)
    m = re.match(r"from\s+(\.+)?([\w.]+)?\s+import\s+(.+)", raw.strip())
    if m:
        dots = m.group(1) or ""
        ref.is_relative = bool(dots)
        ref.relative_dots = len(dots)
        ref.module_path = (m.group(2) or "").strip() or None
        ref.module_stem = (ref.module_path or "").split(".")[-1] or None
        names_part = m.group(3)
        for part in names_part.split(","):
            part = part.strip()
            if not part or part == "*":
                continue
            if " as " in part:
                exported, local = [p.strip() for p in part.split(" as ", 1)]
                ref.import_aliases[local] = exported
                ref.imported_names.append(local)
            else:
                ref.imported_names.append(part)
        return ref
    m2 = re.match(r"import\s+(.+)", raw.strip())
    if m2:
        for part in m2.group(1).split(","):
            mod = part.strip().split(" as ")[0].strip().lstrip(".")
            ref.imported_names.append(mod.split(".")[-1])
            if not ref.module_path:
                ref.module_path = mod
                ref.module_stem = mod.split(".")[-1]
    return ref


def parse_js_import(raw: str) -> ParsedImportRef:
    ref = ParsedImportRef(raw=raw)
    m = re.search(
        r"import\s+(?:(\{[^}]+\})|(\w+)|(\*\s+as\s+(\w+)))\s+from\s+['\"]([^'\"]+)['\"]",
        raw.strip(),
    )
    if not m:
        return ref

    module_raw = m.group(5)
    ref.is_relative = module_raw.startswith(".")
    # Preserve relative markers for resolution; normalize only for stem lookup.
    cleaned = module_raw
    while cleaned.startswith("./") or cleaned.startswith("../"):
        if cleaned.startswith("./"):
            cleaned = cleaned[2:]
        else:
            cleaned = cleaned[3:]
            # keep climbing for stem lookup only
    ref.module_path = cleaned
    ref.module_stem = Path(cleaned).stem.replace(".js", "").replace(".ts", "")

    named = m.group(1)
    default = m.group(2)
    if named:
        inner = named.strip("{} ")
        for part in inner.split(","):
            name = part.strip().split(" as ")[0].strip()
            if name:
                ref.imported_names.append(name)
    elif default:
        ref.imported_names.append(default)
    elif m.group(4):
        ref.imported_names.append(m.group(4))
    return ref


def _build_global_name_index(symbols_by_file: dict[str, list[dict]]) -> dict[str, list[str]]:
    index: dict[str, list[str]] = {}
    for syms in symbols_by_file.values():
        for sym in syms:
            if sym.get("kind") in {"class", "function", "method"}:
                index.setdefault(sym["name"].lower(), []).append(sym["symbol_id"])
    return index


def _build_import_context(
    path: str,
    import_lines: list[str],
) -> dict[str, tuple[str, str]]:
    """Map local callee name -> (resolved_module_path, exported_symbol_name)."""
    ctx: dict[str, tuple[str, str]] = {}
    for raw in import_lines:
        stripped = raw.strip()
        if not stripped:
            continue
        if stripped.startswith("import ") and "from" not in stripped:
            continue
        if "from" in stripped and ("'" in stripped or '"' in stripped):
            ref = parse_js_import(stripped)
            if not ref.module_stem:
                continue
            for local in ref.imported_names:
                ctx[local.lower()] = (ref.module_stem, local)
            continue

        ref = parse_python_import(stripped)
        resolved = _resolve_python_module_path(ref, path)
        if not resolved:
            continue
        for local in ref.imported_names:
            exported = ref.import_aliases.get(local, local)
            ctx[local.lower()] = (resolved, exported)
    return ctx


def resolve_cross_file_calls(
    *,
    symbols_by_file: dict[str, list[dict]],
    imports_by_file: dict[str, list[str]],
    edges: list[dict],
    edge_id_fn,
) -> list[dict]:
    """Resolve ambiguous in-file CALLS edges to cross-file symbol targets via imports."""
    module_index = _build_module_index(symbols_by_file)
    global_names = _build_global_name_index(symbols_by_file)
    import_ctx_by_file = {
        path: _build_import_context(path, lines) for path, lines in imports_by_file.items()
    }

    symbol_file: dict[str, str] = {}
    for path, syms in symbols_by_file.items():
        for sym in syms:
            symbol_file[sym["symbol_id"]] = path

    resolved: list[dict] = []
    seen: set[str] = set()

    for edge in edges:
        if edge.get("edge_type") != "calls":
            continue
        if edge.get("to_symbol_id"):
            continue
        callee = edge.get("to_qualified_name")
        if not callee:
            continue

        caller_sid = edge["from_symbol_id"]
        file_path = symbol_file.get(caller_sid)
        if not file_path:
            continue

        tgt_sid: str | None = None
        confidence = 0.65
        callee_key = callee.lower()
        ctx = import_ctx_by_file.get(file_path, {})

        if callee_key in ctx:
            module_path, exported = ctx[callee_key]
            target_map = _lookup_module(module_index, module_path)
            if target_map:
                tgt_sid = target_map.get(exported) or target_map.get(exported.split(".")[-1])
                confidence = 0.9

        if not tgt_sid:
            candidates = global_names.get(callee_key, [])
            if len(candidates) == 1:
                tgt_sid = candidates[0]
                confidence = 0.72

        if not tgt_sid or tgt_sid == caller_sid:
            continue

        eid = edge_id_fn(caller_sid, tgt_sid, "calls")
        if eid in seen:
            continue
        seen.add(eid)
        resolved.append(
            {
                "edge_id": eid,
                "from_symbol_id": caller_sid,
                "to_symbol_id": tgt_sid,
                "to_qualified_name": callee,
                "edge_type": "calls",
                "confidence": confidence,
                "confidence_label": "inferred" if confidence >= 0.85 else "ambiguous",
            }
        )
    return resolved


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
    module_index = _build_module_index(symbols_by_file)

    edges: list[dict] = []
    seen: set[str] = set()

    for path, import_lines in imports_by_file.items():
        local_ids = _local_importer_ids(symbols_by_file.get(path, []))
        if not local_ids:
            continue

        for raw in import_lines:
            ref = parse_python_import(raw)
            resolved_module = _resolve_python_module_path(ref, path)
            if not resolved_module:
                continue
            target_map = _lookup_module(module_index, resolved_module)
            if not target_map:
                continue

            names = ref.imported_names or list(target_map.keys())
            for name in names:
                tgt_sid = target_map.get(name)
                if not tgt_sid:
                    continue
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
                            "to_qualified_name": name,
                            "edge_type": "uses",
                            "confidence": 0.85,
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
    """Resolve JS/TS import paths to specific imported symbols."""
    module_index = _build_module_index(symbols_by_file)

    edges: list[dict] = []
    seen: set[str] = set()

    for path, import_lines in imports_by_file.items():
        local_ids = _local_importer_ids(symbols_by_file.get(path, []))
        if not local_ids:
            continue
        for raw in import_lines:
            ref = parse_js_import(raw)
            if not ref.module_stem:
                continue
            target_map = _lookup_module(module_index, ref.module_stem)
            if not target_map:
                continue

            names = ref.imported_names or list(target_map.keys())
            for name in names:
                tgt_sid = target_map.get(name)
                if not tgt_sid:
                    continue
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
                            "confidence": 0.8,
                            "confidence_label": "inferred",
                        }
                    )
    return edges
