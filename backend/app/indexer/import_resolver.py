"""Resolve import module strings to project-relative file paths."""
from __future__ import annotations

import os
import re
from pathlib import PurePosixPath

def build_path_index(all_paths: set[str]) -> dict[str, str]:
    """Map normalized module keys and basenames to canonical project paths."""
    index: dict[str, str] = {}
    for path in all_paths:
        norm = path.replace("\\", "/")
        index[norm] = norm
        index[norm.lower()] = norm
        stem = PurePosixPath(norm).stem
        if stem:
            index[stem.lower()] = norm
        no_ext = str(PurePosixPath(norm).with_suffix(""))
        index[no_ext.replace("/", ".").lower()] = norm
        index[no_ext.lower()] = norm
    return index


def resolve_import(
    module: str,
    from_path: str,
    language: str | None,
    path_index: dict[str, str],
    all_paths: set[str],
) -> str | None:
    """Best-effort resolve an import string to a project file path."""
    if not module:
        return None

    module = module.strip().strip("\"'")
    if module.startswith("."):
        return _resolve_relative(module, from_path, language, all_paths)

    candidates = _module_candidates(module, language)
    for key in candidates:
        hit = path_index.get(key.lower())
        if hit:
            return hit

    basename = module.split("/")[-1].split(".")[-1]
    return path_index.get(basename.lower())


def _resolve_relative(
    module: str,
    from_path: str,
    language: str | None,
    all_paths: set[str],
) -> str | None:
    base_dir = str(PurePosixPath(from_path.replace("\\", "/")).parent)
    parts = [p for p in module.split(".") if p]
    up = 0
    while parts and parts[0] == "":
        up += 1
        parts = parts[1:]

    dir_parts = base_dir.split("/") if base_dir and base_dir != "." else []
    if up:
        dir_parts = dir_parts[:-up] if up <= len(dir_parts) else []

    rel_dir = "/".join(dir_parts + parts[:-1]) if parts else "/".join(dir_parts)
    name = parts[-1] if parts else ""

    exts = _extensions_for(language)
    for ext in exts:
        candidate = f"{rel_dir}/{name}{ext}".strip("/") if rel_dir else f"{name}{ext}"
        if candidate in all_paths:
            return candidate
        init = f"{rel_dir}/__init__{ext}".strip("/") if rel_dir else f"__init__{ext}"
        if init in all_paths:
            return init
        index = f"{rel_dir}/index{ext}".strip("/") if rel_dir else f"index{ext}"
        if index in all_paths:
            return index
    return None


def _module_candidates(module: str, language: str | None) -> list[str]:
    mod = module.replace("\\", "/").strip("/")
    keys = [mod, mod.lower()]
    if mod.endswith((".js", ".ts", ".tsx", ".jsx", ".py", ".go", ".rs")):
        keys.append(mod)
    else:
        for ext in _extensions_for(language):
            keys.append(f"{mod}{ext}")
            keys.append(mod.replace(".", f"/{PurePosixPath(mod).name}") + ext)
        keys.append(mod.replace(".", "/"))
        keys.append(mod.replace("/", "."))
    return keys


def _extensions_for(language: str | None) -> tuple[str, ...]:
    mapping: dict[str, tuple[str, ...]] = {
        "python": (".py", ".pyi"),
        "javascript": (".js", ".mjs", ".cjs", ".jsx"),
        "typescript": (".ts", ".tsx", ".js"),
        "go": (".go",),
        "rust": (".rs",),
        "java": (".java",),
        "kotlin": (".kt", ".kts"),
        "ruby": (".rb",),
        "php": (".php",),
        "csharp": (".cs",),
        "swift": (".swift",),
        "c": (".c", ".h"),
        "cpp": (".cpp", ".cc", ".hpp", ".h"),
    }
    return mapping.get(language or "", (".py", ".ts", ".tsx", ".js", ".go", ".rs", ".java"))
