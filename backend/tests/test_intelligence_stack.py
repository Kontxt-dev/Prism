from app.intelligence.stack import detect_stack_from_paths


def test_detect_stack_python_fastapi():
    paths = [
        "backend/app/main.py",
        "backend/requirements.txt",
        "backend/pyproject.toml",
        "docker-compose.yml",
        "frontend/package.json",
        "frontend/next.config.ts",
    ]
    stack = detect_stack_from_paths(paths)
    assert stack["primary_language"] == "python"
    assert "python" in stack["frameworks"]
    assert "docker" in stack["frameworks"]
    assert "nextjs" in stack["frameworks"]


def test_detect_stack_go():
    paths = ["cmd/main.go", "go.mod", "go.sum", "internal/api/handler.go"]
    stack = detect_stack_from_paths(paths)
    assert stack["primary_language"] == "go"
    assert "go" in stack["frameworks"]
