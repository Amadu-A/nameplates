"""Расчётные величины, реальные метрики, переполнение и переносы v2.2."""

import json
from dataclasses import replace

import pytest

from core.settings import ROOT
from domain.layout import Geometry
from domain.plate import InvalidPlate, Parameter, Plate
from infrastructure.fonts import Fonts
from infrastructure.svg import SvgRenderer


@pytest.fixture(scope="module")
def renderer():
    """Загружает реальные исходные шрифты и векторы для расчётных проверок."""
    catalog = json.loads((ROOT / "catalog.json").read_text(encoding="utf-8"))
    return SvgRenderer(ROOT / "assets", [row[0] for row in catalog])


@pytest.fixture
def plate(renderer):
    """Возвращает исходные данные каталога без нормализации технических значений."""
    catalog = json.loads((ROOT / "catalog.json").read_text(encoding="utf-8"))
    return Plate.create([row[1] for row in catalog], labels=renderer.labels)


@pytest.mark.parametrize("width,h", [(100, 3.5), (200, 6.25), (256, 8), (400, 8)])
def test_geometry(width, h, renderer):
    """Контрольные формулы совпадают с ТЗ без промежуточного округления."""
    g = Geometry.calculate(width, renderer.vectors.ratios["logo"])
    assert g.V == 0.75 * width
    assert g.L == width / 3
    assert g.h_logo == pytest.approx(0.1455 * g.L, rel=0.001)
    assert (g.H, g.a, g.S, g.H_k, g.t, g.R, g.r) == pytest.approx(
        (h, h / 2.6, 1.05 * h, 0.72 * h, h / 24, width / 57, h / 7.5)
    )


def test_real_metrics(renderer):
    """Ширина зависит от глифов, а не числа символов; кернинг и нижние выносные измеряются."""
    m = renderer.fonts
    assert m.measure("WWW", 6, "EuropeCond").advance > m.measure("iii", 6, "EuropeCond").advance
    assert m.measure("р", 6, "EuropeCond").bottom > 0
    assert m.measure("AV", 6, "EuropeCond").advance <= sum(
        m.measure(c, 6, "EuropeCond").advance for c in "AV"
    )


def test_standard_layout(renderer, plate):
    """Проверяет формулы координат, отверстия, рамку и измеренные подчёркивания."""
    layout = renderer.engine.fit(plate)
    assert not layout.errors
    g = layout.geometry
    assert g.H == 6.25
    shapes = {s.id: s for s in layout.shapes}
    assert shapes["logo"].x == 6.5 + g.a
    assert shapes["logo"].y == 4 + g.a
    assert shapes["qr"].height == shapes["made-in-russia"].height
    assert shapes["qr"].x + shapes["qr"].width == pytest.approx(g.W - 6.5 - g.a)
    assert shapes["title_frame"].y == shapes["logo"].y + g.h_logo + g.H
    for i, (x, y) in enumerate(((4, 4), (196, 4), (4, 146), (196, 146))):
        assert (shapes[f"hole_{i}"].x + 1.5, shapes[f"hole_{i}"].y + 1.5) == (x, y)
    t = {t.id: t for t in layout.texts}
    assert shapes["order:underline"].x == pytest.approx(t["order:label"].box[2] + g.a)
    assert shapes["order:underline"].x + shapes["order:underline"].width == pytest.approx(
        t["order:value"].box[0] - g.a
    )
    assert shapes["qc_stamp:underline"].x + shapes["qc_stamp:underline"].width == pytest.approx(
        g.W - 6.5 - g.a
    )


@pytest.mark.parametrize("count", [6, 12, 14])
def test_variable_rows(renderer, plate, count):
    """Переменное количество параметров сохраняет порядок и идентификаторы."""
    params = tuple(Parameter(f"p{i}", f"Параметр {i}", str(i)) for i in range(count))
    layout = renderer.engine.fit(replace(plate, parameters=params))
    assert not layout.errors
    assert [t.id for t in layout.texts if t.id.endswith(":label")] == [
        f"p{i}:label" for i in range(count)
    ]
    assert len({t.size for t in layout.texts if t.font == "EuropeCond"}) == 1


def test_reduction_and_lower_limit(renderer, plate):
    """Подбор изменяет весь H и производные; W, V, L, R остаются постоянными."""
    params = tuple(Parameter(f"p{i}", "Параметр", str(i)) for i in range(20))
    layout = renderer.engine.fit(replace(plate, parameters=params))
    assert not layout.errors
    assert 3.5 <= layout.geometry.H < layout.initial_H
    assert layout.reductions
    g = layout.geometry
    assert (g.W, g.V, g.L, g.R) == pytest.approx((200, 150, 200 / 3, 200 / 57))
    assert (g.a, g.S, g.H_k, g.t, g.r) == pytest.approx(
        (g.H / 2.6, g.H * 1.05, g.H * 0.72, g.H / 24, g.H / 7.5)
    )
    impossible = renderer.engine.fit(replace(plate, width=100))
    assert impossible.errors and impossible.geometry.H == 3.5


def test_two_line_label(renderer, plate):
    """Название переносится только при минимальном H без удаления слов или значения."""
    title = "Минимальная допустимая температура стенки под расчётным давлением, °C"
    p = replace(
        plate,
        width=100,
        designation="ВКП",
        description="Емкость",
        parameters=(Parameter("long", title, "-47"),),
    )
    layout = renderer.engine.fit(p)
    assert not layout.errors
    assert layout.wrapped == ["long"]
    texts = [t.value for t in layout.texts if t.id in {"long:label", "long:continued"}]
    assert " ".join(texts) == title
    assert next(t.value for t in layout.texts if t.id == "long:value") == "-47"


def test_symbols(renderer, plate):
    """Степени остаются текстом; отсутствующий Ø имеет явный шрифтовой fallback."""
    p = replace(plate, parameters=(Parameter("symbols", "м³ м² °C ± Ø", "1"),))
    layout = renderer.engine.fit(p)
    assert not layout.errors
    t = next(t for t in layout.texts if t.id == "symbols:label")
    assert any(r.value == "3" and r.size == 0.6 * layout.geometry.H for r in t.runs)
    assert any(r.value == "Ø" and r.font == "Segoe UI Semibold" for r in t.runs)


@pytest.mark.parametrize("width", [0, -1, float("nan"), float("inf"), True])
def test_bad_width(width, plate):
    """Числовые проверки не навязывают произвольного производственного диапазона."""
    with pytest.raises(InvalidPlate):
        Plate.build(
            width,
            plate.designation,
            plate.description,
            plate.parameters,
            plate.phone,
            plate.website,
        )


def test_missing_font(tmp_path):
    """Без обязательного шрифта приложение не выдаёт результат с незаметной подменой."""
    with pytest.raises(FileNotFoundError):
        Fonts(tmp_path)


def test_duplicate_id(plate):
    """Нестабильные неоднозначные идентификаторы не принимаются."""
    with pytest.raises(InvalidPlate):
        Plate.build(200, "ВКП", "Емкость", [Parameter("x", "А"), Parameter("x", "Б")], "", "")
