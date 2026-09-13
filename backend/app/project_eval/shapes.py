"""Repo shapes from AST candidates + parsed manifests. Missing shape ≠ pass."""

from __future__ import annotations

import json
from typing import Any

from app.project_eval.paths import basename

try:
    import tomllib
except ModuleNotFoundError:  # pragma: no cover
    tomllib = None  # type: ignore[assignment]

try:
    import yaml
except ImportError:  # pragma: no cover
    yaml = None  # type: ignore[assignment]


def _parse_json(text: str) -> dict[str, Any] | None:
    try:
        data = json.loads(text)
    except (json.JSONDecodeError, TypeError):
        return None
    return data if isinstance(data, dict) else None


def _parse_toml(text: str) -> dict[str, Any] | None:
    if tomllib is None:
        return None
    try:
        data = tomllib.loads(text)
    except Exception:
        return None
    return data if isinstance(data, dict) else None


def _parse_yaml(text: str) -> dict[str, Any] | None:
    if yaml is None:
        return _parse_yaml_lite(text)
    try:
        data = yaml.safe_load(text)
    except Exception:
        return None
    return data if isinstance(data, dict) else None


def _parse_yaml_lite(text: str) -> dict[str, Any] | None:
    """Fallback mapping parse when PyYAML is missing. Not discovery."""
    data: dict[str, Any] = {}
    for line in (text or "").splitlines():
        if ":" not in line:
            continue
        key, _, rest = line.partition(":")
        key = key.strip()
        if not key or key.startswith("#") or " " in key:
            continue
        data[key] = rest.strip().strip("'\"")
    return data or None


def infer_shapes(
    *,
    candidates: list[Any],
    file_texts: dict[str, str],
) -> list[str]:
    from app.project_eval.schemas import Candidate

    shapes: set[str] = set()
    for c in candidates:
        if isinstance(c, Candidate) and c.kind == "http_entrypoint":
            shapes.add("http")
        if isinstance(c, Candidate) and c.kind == "cli_entrypoint":
            shapes.add("cli")

    for path, text in file_texts.items():
        name = basename(path)
        if name in {"openapi.json", "swagger.json"} or name.endswith(".json"):
            doc = _parse_json(text)
            if doc and ("openapi" in doc or "swagger" in doc or "paths" in doc):
                shapes.add("http")
        if name.endswith((".yaml", ".yml")):
            doc = _parse_yaml(text)
            if doc and ("openapi" in doc or "swagger" in doc or "paths" in doc):
                shapes.add("http")
        if name == "package.json":
            doc = _parse_json(text) or {}
            bins = doc.get("bin")
            if bins:
                shapes.add("cli")
        if name == "pyproject.toml":
            doc = _parse_toml(text) or {}
            scripts = (doc.get("project") or {}).get("scripts") if isinstance(doc.get("project"), dict) else None
            if scripts:
                shapes.add("cli")
        if name in {"Dockerfile", "docker-compose.yml", "docker-compose.yaml"}:
            shapes.add("infra")
        if name in {"go.mod", "Cargo.toml"}:
            shapes.add("lib")

    if not shapes:
        shapes.add("lib")
    return sorted(shapes)


def _openapi_doc(text: str) -> dict[str, Any] | None:
    doc = _parse_json(text)
    if doc and isinstance(doc.get("paths"), dict):
        return doc
    doc = _parse_yaml(text)
    if doc and isinstance(doc.get("paths"), dict):
        return doc
    return None


def extract_openapi_paths(file_texts: dict[str, str], *, max_urls: int = 10) -> list[str]:
    urls: list[str] = []
    for _path, text in file_texts.items():
        doc = _openapi_doc(text)
        if doc is None:
            continue
        servers = doc.get("servers")
        if isinstance(servers, list):
            for row in servers:
                if isinstance(row, dict) and isinstance(row.get("url"), str):
                    urls.append(row["url"])
        paths = doc.get("paths")
        if isinstance(paths, dict):
            for key in list(paths)[:max_urls]:
                if isinstance(key, str):
                    urls.append(key)
        if len(urls) >= max_urls:
            break
    return urls[:max_urls]


_EVAL_MANIFEST_EXACT = frozenset(
    {
        "package.json",
        "pyproject.toml",
        "go.mod",
        "Cargo.toml",
        "openapi.json",
        "openapi.yaml",
        "openapi.yml",
        "swagger.json",
        "swagger.yaml",
        "swagger.yml",
    }
)


def is_eval_manifest(path: str) -> bool:
    """Inventory files needed for CLI/HTTP/shape inference — not every .yaml in the tree."""
    name = basename(path)
    if name in _EVAL_MANIFEST_EXACT:
        return True
    lower = name.lower()
    if lower.endswith((".yaml", ".yml", ".json")) and ("openapi" in lower or "swagger" in lower):
        return True
    return False


def select_eval_manifests(paths: list[str], *, limit: int = 40) -> list[str]:
    """Prefer OpenAPI/swagger and language manifests over nested package.json."""
    openapi: list[str] = []
    core: list[str] = []
    packages: list[str] = []
    seen: set[str] = set()
    for raw in paths:
        path = str(raw or "").replace("\\", "/").lstrip("/")
        if not path or path in seen or not is_eval_manifest(path):
            continue
        seen.add(path)
        name = basename(path).lower()
        if "openapi" in name or "swagger" in name:
            openapi.append(path)
        elif name in {"go.mod", "cargo.toml", "pyproject.toml"}:
            core.append(path)
        else:
            packages.append(path)
    return (openapi + core + packages)[:limit]


def extract_schema_probe_cases(
    file_texts: dict[str, str],
    *,
    max_cases: int = 20,
) -> list[dict[str, Any]]:
    """Capped OpenAPI GET cases. JSON or YAML parse — no README URL regex."""
    cases: list[dict[str, Any]] = []
    for _path, text in file_texts.items():
        doc = _openapi_doc(text)
        if not doc:
            continue
        servers = doc.get("servers") if isinstance(doc.get("servers"), list) else []
        base = ""
        for row in servers:
            if isinstance(row, dict) and isinstance(row.get("url"), str):
                base = str(row["url"]).rstrip("/")
                break
        for route, item in list(doc["paths"].items()):
            if not isinstance(route, str) or not isinstance(item, dict):
                continue
            get = item.get("get")
            if not isinstance(get, dict):
                continue
            schema = None
            responses = get.get("responses") if isinstance(get.get("responses"), dict) else {}
            ok = responses.get("200") or responses.get("default") or {}
            if isinstance(ok, dict):
                content = ok.get("content") if isinstance(ok.get("content"), dict) else {}
                app_json = content.get("application/json") if isinstance(content, dict) else None
                if isinstance(app_json, dict) and isinstance(app_json.get("schema"), dict):
                    schema = app_json["schema"]
            url = f"{base}{route}" if base else route
            cases.append({"url": url, "schema": schema})
            if len(cases) >= max_cases:
                return cases
    return cases


def package_scripts(file_texts: dict[str, str]) -> dict[str, str]:
    for path, text in file_texts.items():
        if basename(path) != "package.json":
            continue
        doc = _parse_json(text) or {}
        scripts = doc.get("scripts")
        if isinstance(scripts, dict):
            return {str(k): str(v) for k, v in scripts.items() if isinstance(v, str)}
    return {}


def package_bins(file_texts: dict[str, str]) -> list[str]:
    """package.json bin values (in-repo paths or argv0)."""
    out: list[str] = []
    for path, text in file_texts.items():
        if basename(path) != "package.json":
            continue
        doc = _parse_json(text) or {}
        bins = doc.get("bin")
        if isinstance(bins, str) and bins.strip():
            out.append(bins.strip())
        elif isinstance(bins, dict):
            for val in bins.values():
                if isinstance(val, str) and val.strip():
                    out.append(val.strip())
    return out
