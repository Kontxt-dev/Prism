"""Detect project stack from config files and path layout."""
from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import dataclass, field


@dataclass
class StackInfo:
    languages: dict[str, int] = field(default_factory=dict)
    frameworks: list[str] = field(default_factory=list)
    databases: list[str] = field(default_factory=list)
    package_managers: list[str] = field(default_factory=list)
    important_paths: list[str] = field(default_factory=list)
    monorepo: bool = False

    def to_json(self) -> dict:
        return {
            "languages": self.languages,
            "frameworks": self.frameworks,
            "databases": self.databases,
            "package_managers": self.package_managers,
            "important_paths": self.important_paths,
            "monorepo": self.monorepo,
            "inferred": True,
        }


_CONFIG_MARKERS: dict[str, str] = {
    "package.json": "npm",
    "pnpm-lock.yaml": "pnpm",
    "yarn.lock": "yarn",
    "pyproject.toml": "python",
    "requirements.txt": "pip",
    "Pipfile": "pipenv",
    "poetry.lock": "poetry",
    "go.mod": "go",
    "Cargo.toml": "cargo",
    "pom.xml": "maven",
    "build.gradle": "gradle",
    "build.gradle.kts": "gradle",
    "Gemfile": "bundler",
    "composer.json": "composer",
    "docker-compose.yml": "docker",
    "docker-compose.yaml": "docker",
    "Dockerfile": "docker",
}

_FRAMEWORK_HINTS: list[tuple[re.Pattern, str]] = [
    (re.compile(r"fastapi|uvicorn", re.I), "fastapi"),
    (re.compile(r"django", re.I), "django"),
    (re.compile(r"flask", re.I), "flask"),
    (re.compile(r"next[./-]?config", re.I), "nextjs"),
    (re.compile(r"nuxt\.config", re.I), "nuxt"),
    (re.compile(r"vite\.config", re.I), "vite"),
    (re.compile(r"react", re.I), "react"),
    (re.compile(r"vue", re.I), "vue"),
    (re.compile(r"angular\.json", re.I), "angular"),
    (re.compile(r"spring", re.I), "spring"),
    (re.compile(r"rails", re.I), "rails"),
    (re.compile(r"laravel", re.I), "laravel"),
    (re.compile(r"gin\.|echo\.", re.I), "go-web"),
]

_DB_HINTS: list[tuple[re.Pattern, str]] = [
    (re.compile(r"postgres|asyncpg|psycopg", re.I), "postgresql"),
    (re.compile(r"mysql|mariadb", re.I), "mysql"),
    (re.compile(r"sqlite", re.I), "sqlite"),
    (re.compile(r"mongodb|pymongo", re.I), "mongodb"),
    (re.compile(r"redis", re.I), "redis"),
    (re.compile(r"qdrant", re.I), "qdrant"),
    (re.compile(r"elasticsearch", re.I), "elasticsearch"),
]

_ENTRY_PATTERNS = (
    "main.py", "app.py", "manage.py", "wsgi.py", "asgi.py",
    "main.go", "index.ts", "index.js", "main.ts", "main.rs",
    "App.tsx", "App.jsx", "app/page.tsx", "src/main.ts",
    "src/index.ts", "lib/main.dart",
)


def detect_stack(
    all_paths: set[str],
    lang_counts: Counter[str],
    file_contents: dict[str, bytes] | None = None,
) -> StackInfo:
    info = StackInfo(languages=dict(lang_counts.most_common(15)))
    contents = file_contents or {}

    for path in all_paths:
        base = path.rsplit("/", 1)[-1]
        if base in _CONFIG_MARKERS:
            pm = _CONFIG_MARKERS[base]
            if pm not in info.package_managers:
                info.package_managers.append(pm)

        for entry in _ENTRY_PATTERNS:
            if path.endswith(entry) or path == entry:
                if path not in info.important_paths:
                    info.important_paths.append(path)

        text_sample = ""
        if path in contents:
            text_sample = contents[path][:8000].decode("utf-8", errors="ignore")
        elif base in ("package.json", "pyproject.toml", "go.mod", "Cargo.toml"):
            continue

        for pattern, fw in _FRAMEWORK_HINTS:
            if pattern.search(path) or (text_sample and pattern.search(text_sample)):
                if fw not in info.frameworks:
                    info.frameworks.append(fw)

        for pattern, db in _DB_HINTS:
            if text_sample and pattern.search(text_sample):
                if db not in info.databases:
                    info.databases.append(db)

    _enrich_from_configs(all_paths, contents, info)

    pkg_json_count = sum(1 for p in all_paths if p.endswith("package.json"))
    info.monorepo = pkg_json_count > 1
    info.important_paths = info.important_paths[:30]
    return info


def _enrich_from_configs(
    all_paths: set[str],
    contents: dict[str, bytes],
    info: StackInfo,
) -> None:
    for path in all_paths:
        if path.endswith("package.json") and path in contents:
            try:
                data = json.loads(contents[path].decode("utf-8", errors="ignore"))
                deps = {**data.get("dependencies", {}), **data.get("devDependencies", {})}
                for dep, fw in (
                    ("next", "nextjs"),
                    ("react", "react"),
                    ("vue", "vue"),
                    ("@angular/core", "angular"),
                    ("express", "express"),
                    ("fastify", "fastify"),
                ):
                    if dep in deps and fw not in info.frameworks:
                        info.frameworks.append(fw)
            except (json.JSONDecodeError, TypeError):
                pass

        if path.endswith("pyproject.toml") and path in contents:
            text = contents[path].decode("utf-8", errors="ignore")
            for pattern, fw in _FRAMEWORK_HINTS:
                if pattern.search(text) and fw not in info.frameworks:
                    info.frameworks.append(fw)
