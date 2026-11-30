# tests/test_regressions.py
"""Граничные сценарии SVG и входного API, которые нельзя молча пропускать."""

import json
import xml.etree.ElementTree as ET

import pytest
from fastapi.testclient import TestClient

from app import app
from core.settings import ROOT
from infrastructure.svg import SvgRenderer


def test_wrong_vector(tmp_path):
    """Не-SVG вместо обязательного логотипа блокирует готовность сервиса."""
    (tmp_path / "logo.svg").write_text("<html/>", encoding="utf-8")
    with pytest.raises(ValueError):
        SvgRenderer(tmp_path, [])


def test_stamp_and_long_value():
    """Заполненное клеймо заменяет пустое место; длинное значение не обрезается."""
    values = [item[1] for item in json.loads((ROOT / "catalog.json").read_text(encoding="utf-8"))]
    values[12] = "ОТК-01"
    values[2] = "x" * 45
    with TestClient(app) as client:
        response = client.post("/api/render", json={"values": values})
    svg = ET.fromstring(response.text)
    texts = [node.text for node in svg.iter() if node.tag.endswith("}text")]
    assert values[2] in texts
    assert values[12] in texts
    assert "stroke-dasharray" not in response.text
