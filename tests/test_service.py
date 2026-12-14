# tests/test_service.py
"""Контракты domain, операции создания, SVG и HTTP без реального сервера."""

import json
import xml.etree.ElementTree as ET
from io import BytesIO

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app import app
from application.generate import GeneratePlate
from core.settings import ROOT
from domain.plate import InvalidPlate, Plate
from infrastructure.svg import SvgRenderer


@pytest.fixture
def values():
    """Возвращает независимую копию примера из единого каталога."""
    return [row[1] for row in json.loads((ROOT / "catalog.json").read_text(encoding="utf-8"))]


def test_svg(values):
    """Макет сохраняет размеры, порядок и знаки, экранируя опасный текст."""
    values[2] = '<script>&"тест"'
    with TestClient(app) as client:
        response = client.post("/api/render", json={"values": values})
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("image/svg+xml")
        svg = ET.fromstring(response.text)
        assert svg.attrib["width"] == "200mm"
        assert svg.attrib["height"] == "150mm"
        ns = {"s": "http://www.w3.org/2000/svg"}
        assert len(svg.findall("s:svg", ns)) == 4
        assert not svg.findall(".//s:script", ns)
        texts = [node.text for node in svg.findall(".//s:text", ns)]
        assert values[2] in texts
        assert texts.index("Номер заказа") < texts.index("Материал")


@pytest.mark.parametrize("value", ["", "   ", "x" * 2049, "abc\n", "\x00", "\ud800"])
def test_invalid(values, value):
    """Некорректные и слишком длинные значения не попадают в макет."""
    values[0] = value
    if value == "abc\n":
        values[0] = "abc\ndef"
    with pytest.raises(InvalidPlate):
        Plate.create(values)


def test_boundaries(values):
    """Допускает пустые необязательные поля и точные предельные длины."""
    values[0] = "x" * 45
    values[1] = "x" * 65
    values[8] = values[12] = ""
    assert Plate.create(values).values[8] == ""
    with pytest.raises(InvalidPlate):
        Plate.create(values[:-1])


def test_dependency_failure(values):
    """Use-case не подменяет ошибку адаптера фиктивно успешным файлом."""

    class BrokenRenderer:
        """Подмена renderer с воспроизводимым отказом."""

        def render(self, plate: Plate) -> str:
            """Имитирует недоступный адаптер вывода."""
            raise OSError("renderer unavailable")

    with pytest.raises(OSError):
        GeneratePlate(BrokenRenderer()).execute(values)


def test_missing_assets(tmp_path):
    """Приложение не готово к работе без обязательных знаков."""
    with pytest.raises(FileNotFoundError):
        SvgRenderer(tmp_path, [])


def test_favicons():
    """Страница подключает доступные векторный и многоразмерный значки."""
    with TestClient(app) as client:
        page = client.get("/").text
        assert 'rel="icon" href="/static/favicon.svg"' in page
        assert 'rel="icon" href="/favicon.ico"' in page
        svg = client.get("/static/favicon.svg")
        assert svg.headers["content-type"].startswith("image/svg+xml")
        assert ET.fromstring(svg.content).tag == "{http://www.w3.org/2000/svg}svg"
        ico = client.get("/favicon.ico")
        assert ico.headers["content-type"] == "image/x-icon"
        with Image.open(BytesIO(ico.content)) as image:
            assert image.ico.sizes() == {(16, 16), (32, 32), (48, 48)}
            for size in image.ico.sizes():
                assert image.ico.getimage(size).size == size


def test_http(values):
    """Проверяет страницу, статику, health, каталог и ожидаемые ошибки HTTP."""
    with TestClient(app) as client:
        assert client.get("/").status_code == 200
        assert client.get("/health").json() == {"status": "ok"}
        assert len(client.get("/api/catalog").json()) == 16
        assert client.get("/static/js/editor.js").status_code == 200
        assert client.post("/api/render", json={"values": []}).status_code == 422
        values[0] = ""
        assert client.post("/api/render", json={"values": values}).status_code == 422
