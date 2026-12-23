"""Проверки разделения контекстов, импорта, структуры и условий выдачи."""

import json
import zipfile

import pytest
from docx import Document
from docx.oxml.ns import qn
from fastapi.testclient import TestClient

from app import app
from application.documentation import history, metadata
from core.settings import ROOT
from domain.documentation import (
    FORM,
    DocumentError,
    classify,
    heading,
    missing_columns,
    normalize,
    sheet_issues,
)
from domain.observations import diameters, dimensions
from infrastructure.documents import bind_callouts, callouts
from infrastructure.studio_inputs import PROFILE, LocalDirectory, check_word, paired_sort_handles
from infrastructure.studio_rules import RULES, Audit, process_paragraphs, process_tables
from infrastructure.studio_word import HEADINGS, NT, gallery, toc

DN = json.loads((ROOT / "assets/dn.json").read_text(encoding="utf-8"))


def origin():
    """Два разных листа РД."""
    return dict(id="one", revision="Изм. 3", pages=[dict(sheet="3"), dict(sheet="2")])


@pytest.mark.parametrize(
    "od,t,dn", [(219, 6, "200"), (159, 4.5, "150"), (219.1, 6, ""), (159, 6, ""), (219, 5, "")]
)
def test_exact_rules(od, t, dn):
    """Справочник без выносок не округляет наружный диаметр или стенку."""
    flow = dict(parameters=dict(pipe=dict(OD=od, wall=t, text="труба")))
    got = diameters(origin(), 1, flow, DN)
    assert got["value"] == dn
    if dn:
        assert (
            got["status"] == ("auto" if od == 159 else "review")
            and got["source"]["method"] == "справочник"
        )


def test_named_supply():
    """Отсекает Т11, соседнюю ветвь и обратку; конфликт прямых наблюдений не скрывается."""
    words = [
        ([10, 10 + i * 8, 22, 18 + i * 8], t)
        for i, t in enumerate(["В", "СВ2,", "T1,", "Д", "У", "150"])
    ]
    # Вертикальная выноска на повёрнутой странице.
    records = list(callouts(words, 2))
    assert len(records) == 1
    ev = records[0]
    arrow = dict(connection=dict(text="В СВ2"), line="Т1.5", leg="supply", parameters={})
    bind_callouts(
        [arrow], [dict(ev, name="В СВ20"), dict(ev, line="Т11"), dict(ev, name="Из СВ2", line="Т2")]
    )
    assert not arrow.get("callouts")
    bind_callouts([arrow], records)
    val = diameters(origin(), 1, arrow, DN)
    assert val["value"] == "150" and val["source"]["sheet"] == "2" and val["source"]["page"] == 2
    bind_callouts([arrow], [dict(ev, dn="200")])
    assert diameters(origin(), 1, arrow, DN)["status"] == "conflict"


def test_bases():
    """Дубликаты не мешают выбору, разным основаниям одного округления нужен выбор."""
    item = dict(
        page=1,
        axis="height",
        marks=[[1, 2, 3, 4], [1, 8, 2, 9]],
        text="+1.210 − 0.000",
        value=1210,
        rounded=1300,
        reason="Оси",
        priority=False,
    )
    doc = origin()
    doc["dimensions"] = [item, item]
    assert dimensions(doc)["height"]["value"] == "1300"
    assert len(dimensions(doc)["height"]["options"]) == 1
    doc["dimensions"].append(dict(item, text="+1.210 − 0.005", value=1205))
    assert dimensions(doc)["height"]["status"] == "conflict"
    doc["dimensions"] = [dict(item, marks=[[1, 2, 3, 4]])]
    assert dimensions(doc)["height"]["status"] == "missing"


def test_registry():
    """Сверяет точный состав 75 кодов."""
    assert set(RULES) == {
        f"{prefix}-{i:02d}"
        for prefix, total in zip(
            "ТИТ ОСН ВЕД ТЕК СНД СОК ТАБ ЧИС".split(), [7, 16, 6, 11, 6, 2, 13, 14]
        )
        for i in range(1, total + 1)
    }


@pytest.mark.parametrize(
    "text,expected",
    [
        ("Подача 12.50 м3/час", "Подача 12,50\u00a0м³/ч"),
        ("+70 °С", "плюс 70\u00a0°С"),
        ("300х500 мм", "300×500\u00a0мм"),
        ("Ду150/125", "DN150/125"),
        ("№87", "№\u00a087"),
        ("5%", "5\u00a0%"),
        ("СН4", "CH4"),
        ("В СО 1", "В СО 1"),
        ("Угарный газ СО", "Угарный газ CO"),
        ("10-12 мм", "от 10 до 12\u00a0мм"),
        ("120/155-16-2-АР1.5", "120/155-16-2-АР1.5"),
        ("Ø219×6", "Ø219×6"),
        ("ГОСТ Р 2.105-2019", "ГОСТ Р 2.105-2019"),
    ],
)
def test_normalization(text, expected):
    """Не повреждает шифры и значимые нули при повторе."""
    actual = list(normalize(text))
    assert (actual[-1][-1] if actual else text) == expected
    assert not list(normalize(expected))


def test_source_and_history():
    """Не объединяет проекты и сохраняет историю правок."""
    directory = LocalDirectory(dict(version="1", records={"УЧ-1": {"chief": "Из снимка"}}))
    u = dict(name="a", role="text", id="0", code="", sheet="")
    meta = metadata([(u, "Обозначение: УЧ-1\nТом 2")], directory, PROFILE)
    assert meta["project"] == "УЧ-1" and any(v["value"] == "Из снимка" for v in meta["fields"])
    meta = metadata([(u, "Обозначение: УЧ-1"), (u, "Обозначение: УЧ-2")], directory, PROFILE)
    assert not meta["project"]
    meta["units"] = [u]
    req = dict(
        values={"volume": "2"}, edits={}, units=[{k: v for k, v in u.items() if k != "name"}]
    )
    req["history"] = history(None, req, meta, "Автор")
    more = history(req, dict(req, values={"volume": "3"}), meta, "Автор")
    assert len(more) == 2 and more[-1]["before"] == "2"


def test_roles_and_order():
    """Пропуски и дубликаты контролируются внутри обозначения."""
    assert classify("Коммерческое предложение") == "offer"
    assert classify("Схема", True) == "drawing"
    assert heading("12.1 Архитектурные решения", "Normal", PROFILE["profiles"], "А-АР") == 1
    assert heading("12.1 Другое", "Normal", PROFILE["profiles"], "А-АР") == 2
    assert heading("12.1 Другое", "Normal", {"АР": ["Другое"]}, "А-АР") == 1
    assert not list(sheet_issues([dict(role="drawing", sheet="1", code=v) for v in "AB"]))
    errors = list(sheet_issues([dict(role="drawing", sheet=str(i)) for i in (1, 4, 15, 15, 18)]))
    assert len(errors) == 2 and "2, 3" in errors[0][1]
    assert not missing_columns([FORM])
    for i, name in enumerate(FORM):
        assert name in missing_columns([FORM[:i] + [""] + FORM[i + 1 :]])


def test_gallery():
    """Проверяет настоящие стили, уровни, заголовок и заполненный кэш TOC."""
    doc = Document()
    gallery(doc, True)
    audit = Audit(dict(gost=True, history=[], values={}, edits={}))
    audit.unit = dict(id="0", role="text")
    doc.add_heading("1. Устройство.", 1)
    doc.add_paragraph("Показатель 12%")
    process_paragraphs(doc, audit, True, True)
    assert doc.paragraphs[0].text == "1 Устройство"
    assert doc.paragraphs[1].text == "Показатель 12\u00a0%"
    toc(doc, [audit.blocks[0]], True)
    for name in HEADINGS + [
        NT,
        "НТ цифры",
        "НТ точки",
        "НТ точки под точками",
        "НТ Основной заголовок",
        "НТ Второй заголовок титула",
    ]:
        assert doc.styles[name].quick_style
    assert doc.styles[HEADINGS[1]].element.find(".//" + qn("w:outlineLvl")).get(qn("w:val")) == "1"
    assert doc.styles["TOC Heading"].element.find(".//" + qn("w:outlineLvl")) is None
    assert "PAGEREF" in doc.element.xml and " TOC " in doc.element.xml


def test_table_safety():
    """Неполная форма блокируется, десятичные знаки не обрезаются."""
    doc = Document()
    gallery(doc, False)
    tab = doc.add_table(rows=3, cols=2)
    tab.cell(0, 0).text = "Поз."
    tab.cell(1, 0).text = "1,00"
    tab.cell(2, 0).text = "1,1"
    a = Audit(dict(gost=True, values={}, history=[], edits={}))
    a.unit = dict(id="0", role="spec")
    process_tables(doc, a, False, True)
    assert tab.cell(1, 0).text == "1,00"
    assert set(x["code"] for x in a.items) >= {"СПЕЦ-01", "ТАБ-11", "ТАБ-08"}
    assert any(x["level"] == "блокирует выпуск" for x in a.items)


def test_macro(tmp_path):
    """Прерывает обработку до запуска конвертера."""
    path = tmp_path / "a.docx"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("word/document.xml", "<doc/>")
        archive.writestr("word/vbaProject.bin", b"unsafe")
    with pytest.raises(DocumentError):
        check_word(path, tmp_path / "out.docx")


def test_access_and_limits():
    """Проверяет право на загрузку, страницу, правку, протокол и удаление."""
    with TestClient(app) as c:
        api = "/api/documentation"
        assert c.post(api, json=dict(files=[dict(name="file.zip", size=5)])).status_code == 415
        t = c.post(api, json=dict(files=[dict(name="file.docx", size=5)])).json()
        path = api + "/" + t["id"]
        header = {"X-Document-Key": t["token"]}
        for suffix in ["", "/1/page/1", "/1/file/protocol", "/1/file/docx", "/1/file/json"]:
            assert c.get(path + suffix).status_code == 404
        assert c.get(path + "/1/file/pdf", headers=header).status_code == 409
        assert c.delete(path).status_code == 404
        assert c.put(path, headers=header, content=b"1").status_code == 400
        assert c.get(path, headers=header).status_code == 404


def test_dwg_draw_order():
    """Восстанавливает только пропущенную пару в таблице порядка без изменения геометрии."""
    prefix = b"331\r\nAA\r\n100\r\nAcDbSortentsTable\r\n"
    suffix = b"  0\r\nLINE\r\n331\r\nAB\r\n  0\r\n"
    raw = prefix + b"331\r\nAA\r\n331\r\nBB\r\n  5\r\nCC\r\n331\r\nDD\r\n" + suffix
    result = paired_sort_handles(raw)
    assert (
        result
        == prefix
        + b"331\r\nAA\r\n  5\r\nAA\r\n331\r\nBB\r\n  5\r\nCC\r\n331\r\nDD\r\n  5\r\nDD\r\n"
        + suffix
    )
    assert paired_sort_handles(result) == result
