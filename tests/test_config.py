# tests/test_config.py
"""Проверяет настройки, архитектурные границы и безопасный Compose без Docker."""

import ast
import json

import yaml

from core.settings import ROOT, Settings


def test_settings(tmp_path, monkeypatch):
    """Частный override перекрывает каталог, окружение перекрывает оба файла."""
    baseline = tmp_path / ".env.example"
    private = tmp_path / ".env"
    baseline.write_text("LOG_LEVEL=INFO", encoding="utf-8")
    private.write_text("LOG_LEVEL=WARNING", encoding="utf-8")
    monkeypatch.delenv("LOG_LEVEL", raising=False)
    assert Settings(_env_file=(baseline, private)).log_level == "WARNING"
    monkeypatch.setenv("LOG_LEVEL", "ERROR")
    assert Settings(_env_file=(baseline, private)).log_level == "ERROR"


def test_compose():
    """Сервис изолирован, журналы ограничены, а образ запускается без root."""
    config = yaml.safe_load((ROOT / "compose.yaml").read_text(encoding="utf-8"))
    service = config["services"]["web"]
    assert config["name"] == "neoterm-nameplates"
    assert service["read_only"]
    assert service["logging"]["options"]["max-file"] == "5"
    assert "ai-shared" not in json.dumps(config)
    assert "USER 10001" in (ROOT / "Dockerfile").read_text(encoding="utf-8")


def test_architecture():
    """Domain и application не зависят от HTTP и конкретной инфраструктуры."""
    for folder in ["domain", "application"]:
        for path in (ROOT / folder).glob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom):
                    assert (node.module or "").split(".")[0] not in {
                        "fastapi",
                        "infrastructure",
                        "web",
                        "httpx",
                        "sqlalchemy",
                    }


def test_documentation():
    """У каждого Python-файла, класса и функции есть русская документация."""
    for path in ROOT.rglob("*.py"):
        if {"__pycache__", ".venv", ".git", "node_modules"} & set(path.parts):
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        assert ast.get_docstring(tree), path
        for node in ast.walk(tree):
            if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                assert ast.get_docstring(node), (path, node.name)
