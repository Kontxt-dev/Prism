from __future__ import annotations

from collections import Counter
from pathlib import PurePosixPath


def detect_stack_from_paths(file_paths: list[str]) -> dict[str, list[str] | str | None]:
    """Infer project stack from indexed file paths (no file reads required)."""
    paths = [p.replace("\\", "/") for p in file_paths]
    names = {PurePosixPath(p).name for p in paths}
    lowered = " ".join(paths).lower()

    languages: Counter[str] = Counter()
    for path in paths:
        ext = PurePosixPath(path).suffix.lower()
        lang = _ext_language(ext)
        if lang:
            languages[lang] += 1

    frameworks: list[str] = []
    if "package.json" in names:
        frameworks.append("node")
    if "pyproject.toml" in names or "requirements.txt" in names:
        frameworks.append("python")
    if "go.mod" in names:
        frameworks.append("go")
    if "Cargo.toml" in names:
        frameworks.append("rust")
    if "pom.xml" in names or "build.gradle" in names:
        frameworks.append("java")
    if "docker-compose.yml" in names or "docker-compose.yaml" in names:
        frameworks.append("docker")
    if "next.config.js" in names or "next.config.ts" in names or "/.next/" in lowered:
        frameworks.append("nextjs")
    if "/fastapi" in lowered or "from fastapi" in lowered:
        frameworks.append("fastapi")
    if "prisma/schema.prisma" in lowered:
        frameworks.append("prisma")

    primary = languages.most_common(1)[0][0] if languages else None
    return {
        "primary_language": primary,
        "languages": dict(languages),
        "frameworks": sorted(set(frameworks)),
        "package_managers": _detect_package_managers(names),
    }


def _ext_language(ext: str) -> str | None:
    return {
        ".py": "python",
        ".js": "javascript",
        ".jsx": "javascript",
        ".ts": "typescript",
        ".tsx": "typescript",
        ".go": "go",
        ".rs": "rust",
        ".java": "java",
        ".rb": "ruby",
        ".php": "php",
        ".c": "c",
        ".cpp": "cpp",
        ".cs": "csharp",
        ".kt": "kotlin",
        ".scala": "scala",
        ".swift": "swift",
    }.get(ext)


def _detect_package_managers(names: set[str]) -> list[str]:
    managers: list[str] = []
    if "package-lock.json" in names or "yarn.lock" in names or "pnpm-lock.yaml" in names:
        managers.append("npm")
    if "poetry.lock" in names or "uv.lock" in names:
        managers.append("python")
    if "go.sum" in names:
        managers.append("go")
    return managers
