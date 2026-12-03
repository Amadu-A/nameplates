"""HTTP, автономность SVG, встроенный PDF и настоящий редактируемый DXF."""

import base64
import json
import re
import xml.etree.ElementTree as ET
from io import BytesIO, StringIO

import ezdxf
import pytest
from fastapi.testclient import TestClient
from fontTools.ttLib import TTFont
from pypdf import PdfReader

from app import app


@pytest.fixture
def client():
    """Создаёт реальный HTTP-клиент без внешней сети."""
    with TestClient(app) as connection:
        yield connection


@pytest.fixture
def payload(client):
    """Использует серверный шаблон как единственный источник исходных данных."""
    data = client.get("/api/template").json()
    data.pop("limits")
    return data


def test_standalone_svg(client, payload):
    """SVG содержит исходный viewBox, редактируемый текст и настоящие шрифты в data URL."""
    r = client.post("/api/render", json=payload)
    assert r.status_code == 200
    root = ET.fromstring(r.text)
    assert root.attrib["viewBox"] == "0 0 200 150"
    fonts = re.findall(r"base64,([A-Za-z0-9+/=]+)", r.text)
    assert len(fonts) == 2
    families = [TTFont(BytesIO(base64.b64decode(f)))["name"].getDebugName(1) for f in fonts]
    assert families == ["EuropeCond", "Segoe UI Semibold"]
    assert 'viewBox="52.6669 38.8042 188.7901 27.4621"' in r.text
    assert "http://" not in r.text.replace("http://www.w3.org/2000/svg", "")
    ns = {"s": "http://www.w3.org/2000/svg"}
    assert root.findall("s:text/s:tspan", ns)
    assert all(e.attrib["stroke"] == "#1B1918" for e in root.findall("s:line", ns))


@pytest.mark.parametrize("width", [100, 200])
def test_pdf_and_dxf(client, payload, width):
    """Проверяет физическую страницу, встроенные шрифты, кириллицу и CAD-примитивы."""
    if width == 100:
        payload.update(
            width=100,
            designation="ВКП",
            description="Емкость",
            parameters=payload["parameters"][:1],
        )
    pdf = client.post("/api/export/pdf", json=payload)
    assert pdf.status_code == 200
    page = PdfReader(BytesIO(pdf.content)).pages[0]
    assert (float(page.mediabox.width), float(page.mediabox.height)) == pytest.approx(
        (width * 72 / 25.4, width * 0.75 * 72 / 25.4), abs=0.01
    )
    assert payload["designation"] in page.extract_text()
    fonts = page["/Resources"]["/Font"]
    assert len(fonts) >= 2
    assert all(
        "/FontFile3" in f.get_object()["/DescendantFonts"][0].get_object()["/FontDescriptor"]
        or "/FontFile2" in f.get_object()["/DescendantFonts"][0].get_object()["/FontDescriptor"]
        for f in fonts.values()
    )
    assert not page["/Resources"].get("/XObject")
    response = client.post("/api/export/dxf", json=payload)
    assert response.status_code == 200
    doc = ezdxf.read(StringIO(response.content.decode("utf-8")))
    assert not doc.audit().has_errors
    assert doc.units == 4
    model = doc.modelspace()
    assert len(model.query("CIRCLE")) == 4
    assert all(e.dxf.radius == 1.5 and e.dxf.linetype == "HOLES" for e in model.query("CIRCLE"))
    assert payload["designation"] in [e.dxf.text for e in model.query("TEXT")]
    assert len(model.query("HATCH")) >= 4
    assert not model.query("IMAGE")
    assert "EuropeCond" in doc.styles and "Segoe_UI_Semibold" in doc.styles
    assert any(e.dxf.halign == 2 for e in model.query("TEXT"))
    assert response.headers["content-disposition"].endswith(f'{width}x{width * 0.75:g}.dxf"')


def test_invalid_layout_blocks_export(client, payload):
    """Полный пример 100 мм диагностируется, но не выдаётся производственным файлом."""
    payload["width"] = 100
    report = client.post("/api/layout", json=payload).json()
    assert not report["report"]["valid"]
    assert report["svg"] is None
    assert report["report"]["errors"]
    for endpoint in ("/api/render", "/api/export/pdf", "/api/export/dxf"):
        assert client.post(endpoint, json=payload).status_code == 422


@pytest.mark.parametrize("width", [True, "200", 0, -100, "NaN"])
def test_transport_width(client, payload, width):
    """Транспорт не превращает логические и строковые значения в корректный размер."""
    payload["width"] = width
    assert client.post("/api/render", json=payload).status_code == 422


@pytest.mark.parametrize("width", [float("inf"), float("nan"), 1e308, 5081])
def test_extreme_width(client, payload, width):
    """Чрезмерная ширина даёт читаемый отказ до расчёта и скачивания."""
    payload["width"] = width
    for endpoint in ("/api/layout", "/api/render", "/api/export/pdf", "/api/export/dxf"):
        response = client.post(
            endpoint, content=json.dumps(payload), headers={"Content-Type": "application/json"}
        )
        assert response.status_code == 422
        assert response.json()["detail"]


def test_holes_inside_rounded_outline(client, payload):
    """Фиксированные отверстия не могут пересекать внешнее скругление."""
    payload["width"] = 1000
    result = client.post("/api/layout", json=payload).json()
    assert any("отверстия заходят на скругление" in error for error in result["report"]["errors"])
    assert result["svg"] is None


def test_mixed_contract_and_unknown_format(client, payload):
    """Неоднозначный контракт и фиктивный CDR явно отклоняются."""
    payload["values"] = ["x"] * 16
    assert client.post("/api/render", json=payload).status_code == 422
    payload.pop("values")
    assert client.post("/api/export/cdr", json=payload).status_code == 422


def test_font_substitution_is_reported(client, payload):
    """Замена отсутствующего технического символа не считается молча утверждённой."""
    payload["parameters"] = [{"id": "diameter", "label": "Ø, мм", "value": "50"}]
    report = client.post("/api/layout", json=payload).json()["report"]
    assert report["valid"] and report["requires_approval"]
    assert any("Ø" in w and "Segoe" in w for w in report["warnings"])
