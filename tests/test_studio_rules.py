"""Парные прогоны профиля на сгенерированных документах без реальных реквизитов."""

from docx import Document
from docx.enum.section import WD_SECTION
from docx.oxml.ns import qn
from docx.shared import Mm
from fastapi.testclient import TestClient

from app import app
from application.documentation import metadata
from domain.documentation import FORM, LABELS, SIGNERS
from infrastructure.studio_inputs import PROFILE, LocalDirectory
from infrastructure.studio_publish import anchors, register, section_styles, update, volume_toc
from infrastructure.studio_rules import RULES, Audit, process_paragraphs, process_tables
from infrastructure.studio_word import gallery, title
from web import documentation


def audit(active, values=None):
    """Формирует состояние без исходного протокола."""
    a = Audit(dict(gost=active, brand=False, values=values or {}, history=[], edits={}))
    a.unit = dict(id="0", name="Тест", role="text", caption="Раздел", notes=[])
    return a


def codes(a):
    """Возвращает только коды оригинального реестра."""
    return {entry["code"] for entry in a.items} & RULES.keys()


def body(active):
    """Создаёт структурные дефекты, примеры чисел и многострочную таблицу."""
    d = Document()
    gallery(d, False, active)
    a = audit(active)
    d.add_heading("1. Общие положения.", 1)
    for line in [
        "1 " + "незаконченный пункт " * 10,
        "- часть",
        "- конец",
        "При этом уточнить.",
        "где: V^2 — параметр",
        "Приложение 1",
        "12.50 м3/час 120х220 мм, 5%, №87, +20…+35 °С, 1-3 мм, Ду50, СН4",
        "Ширина: 1 мм",
        "Ширина: 2 м",
        "Площадь м²",
        "СОУЭ — описание из проекта",
        "Использованы СОУЭ и МГН",
        "По СП 155.1330.2014 и ГОСТ Р 70628.2-2017",
        "Термины и определения",
        "Ссылочные нормативные документы",
        "- ГОСТ Р 70628.2-2025.;",
        "Постановление N 87",
        "Библиография",
        "Таблица 1 - Контроль",
    ]:
        d.add_paragraph(line)
    table = d.add_table(rows=6, cols=3)
    table.cell(0, 0).text = "Показатель."
    table.cell(1, 0).merge(table.cell(1, 2)).text = "Раздел таблицы"
    table.cell(2, 0).text = "1,00"
    table.cell(3, 0).text = "1,1"
    table.cell(3, 1).text = "Примечание к строке"
    table.cell(4, 2).merge(table.cell(5, 2)).text = "Общее значение"
    process_paragraphs(d, a, False, active)
    process_tables(d, a, False, active)
    a.finish()
    return d, a


def test_body_rules():
    """Проверяет действия, диагностические правила и отключение обоих слоёв."""
    doc, a = body(True)
    expected = {key for key in RULES if key.startswith(("ТЕК", "СОК", "СНД", "ЧИС", "ТАБ"))}
    assert (expected | {"ВЕД-06"}) - codes(a) == set()
    assert "от плюс 20 °С до плюс 35 °С" in doc.element.xml
    assert "12,50 м³/ч" in doc.element.xml
    assert "СОУЭ — описание из проекта" in doc.element.xml
    headings = [b["text"] for b in a.blocks if b["level"]]
    assert headings.index("Обозначения и сокращения") < headings.index("Термины и определения")
    assert doc.tables[0].cell(0, 0).text == "Показатель"
    assert doc.tables[0].cell(2, 1).text == "—"
    assert doc.tables[0].cell(2, 0).text == "1,00"
    assert doc.tables[0].rows[0]._tr.xpath("./w:trPr/w:tblHeader")
    assert any(i["code"] == "СНД-04" and i["reason"].startswith("Добавьте") for i in a.items)
    raw, off = body(False)
    assert not codes(off)
    assert "12.50 м3/час" in raw.element.xml and raw.tables[0].cell(0, 0).text == "Показатель."
    assert raw.tables[0].cell(2, 1).text == ""


def test_forms():
    """Проверяет графы, порядок, номера, рамки, заголовок, исключения и блокировки."""
    values = {k: "Тест " + str(i) for i, k in enumerate(LABELS)}
    values.update(
        object="Объект Зона 9 Книга 7",
        stage="Этап 2",
        code="А-01",
        volume="5",
        date="23.12.26",
        kind="Рабочая документация",
        approval="",
        section="Общеплощадочные работы",
    )
    d = Document()
    gallery(d, False)
    title(d, values)
    assert "СОГЛАСОВАНО" in d.element.xml and "УТВЕРЖДАЮ" not in d.element.xml
    assert "Том 5" in d.element.xml and "Для служебного пользования" in d.element.xml
    meta = metadata([], LocalDirectory(PROFILE["projects"]), PROFILE)
    meta["fields"][0]["options"] = {"А-01": "Исходник"}
    parts = []
    for i, role in enumerate(["title", "text", "register", "drawing", "spec"]):
        if i:
            d.add_section(WD_SECTION.NEW_PAGE)
        sec = d.sections[-1]
        sec.page_width, sec.page_height = Mm(210), Mm(297)
        parts.append(
            dict(
                id=str(i),
                name="Тест",
                role=role,
                caption="Вид",
                stamp=False,
                notes=[],
                checks=[],
                code="",
                sheet="1",
            )
        )
    enabled = audit(True, values)
    enabled.verify(meta, parts)
    section_styles(d, parts, enabled, 5)
    tab = d.sections[1].first_page_footer.tables[0]
    assert [row.cells[0].text for row in tab.rows[1:]] == [LABELS[k] for k in SIGNERS]
    assert tab.cell(1, 3).text == "23.12.26"
    assert tab.cell(1, 4).text == "Объект · Этап 2"
    assert tab.cell(2, 4).text == ""
    assert tab.cell(4, 4).text == "Стадия Р"
    assert tab.cell(4, 6).text == "5" and tab.cell(5, 5).text == "Формат А4"
    assert tab.cell(3, 4).text == "Вид"
    assert "PAGE" in tab.cell(4, 5)._tc.xml
    assert not d.sections[1].footer.tables[0].cell(4, 6).text
    assert d.sections[1]._sectPr.find(qn("w:pgBorders")) is not None
    update(d, [], 7)
    assert tab.cell(4, 6).text == "7"
    reg = register([dict(parts[3], sheet=str(n)) for n in (1, 2)], enabled)
    assert reg.tables[0].cell(1, 2).text == "2 л." and reg.tables[0].cell(2, 2).text == "2 л."
    expected = {key for key in RULES if key.startswith(("ТИТ", "ОСН", "ВЕД"))} - {
        "ВЕД-05",
        "ВЕД-06",
    }
    assert expected <= codes(enabled) and not any("блок" in e["level"] for e in enabled.items)
    errors = audit(True)
    errors.verify(meta, parts + [dict(parts[3])])
    assert {"ТИТ-01", "ТИТ-02", "ТИТ-05", "ТИТ-07", "ВЕД-05"} <= {
        i["code"] for i in errors.items if "блок" in i["level"]
    }
    off = audit(False)
    off.verify(meta, parts)
    assert not codes(off)


def test_manual_specification():
    """Повторно проверяет состав девяти граф при ручной правке заголовка."""
    for text, blocked in [("Примечание", False), ("Характеристика", True)]:
        doc = Document()
        gallery(doc, False)
        table = doc.add_table(rows=2, cols=9)
        for c, label in zip(table.rows[0].cells, FORM):
            c.text = label
        a = audit(True)
        a.unit["role"] = "spec"
        a.req["edits"] = {"NTU0T0R0C8B0": text}
        process_tables(doc, a, False, True)
        assert any(it["level"].startswith("блок") for it in a.items) is blocked


def test_expiry_and_shutdown(monkeypatch):
    """Удаляет каталоги работ при истечении времени и остановке сервиса."""
    roots = []
    init = documentation.Task.__init__

    def capture(task, *args):
        """Запоминает пути во временной области теста."""
        init(task, *args)
        roots.append(task.root)

    monkeypatch.setattr(documentation.Task, "__init__", capture)
    with TestClient(app) as c:
        api = "/api/documentation"
        req = {"files": [dict(name="file.docx", size=5)]}
        one = c.post(api, json=req).json()
        two = c.post(api, json=req).json()
        path = api + "/" + one["id"]
        assert c.get(path, headers={"X-Document-Key": two["token"]}).status_code == 404
        assert all(p.exists() for p in roots)
        monkeypatch.setattr(documentation, "TTL", -1)
        assert c.get(path, headers={"X-Document-Key": one["token"]}).status_code == 404
        assert all(not p.exists() for p in roots)
        assert c.post(api, json=req).is_success
        assert roots[-1].exists()
    assert not roots[-1].exists()


def test_volume_and_refs():
    """Проверяет связь полей формул, листов, таблицы и раздела с разными закладками."""
    a = audit(True)
    doc = Document()
    gallery(doc, False)
    doc.add_heading("1 Устройство", 1)
    doc.add_paragraph("Таблица 2 — Размеры")
    doc.add_paragraph("y = 2x (3)")
    doc.add_paragraph("См. раздел 1, таблицу 2, формулу (3), лист 4.")
    process_paragraphs(doc, a, False, True)
    unit = dict(id="1", role="drawing", sheet="4", code="А-01", caption="План")
    reg = register([unit], a)
    a.finish()
    assert len(doc.paragraphs[-1]._p.xpath(".//w:instrText")) == 4
    assert "NTREG0" in reg.element.xml
    contents = Document()
    gallery(contents, False)
    rows = volume_toc(
        contents,
        [
            ({"role": "title"}, None),
            (a.unit | dict(role="text", id="0", caption="Текст"), doc),
            (unit, None),
        ],
        False,
    )
    assert [b["id"] for b in rows] == ["NTUnit2", "NTUnit3"]
    assert "PAGEREF NTUnit3" in contents.element.xml and "Лист 4" in contents.element.xml


def test_writer_escapes_and_same_heading():
    """Назначение Writer с 5F важнее совпадения с копией заголовка в содержании."""

    class Print(list):
        """Минимальная карта назначений для неоднозначной второй страницы."""

        def resolve_names(self):
            """Строка также встречается в начале ТЧ, точная закладка ведёт на четвёртую."""
            return {"StudioBody": {"page": 2}, "NTU05F1B0": {"page": 3}}

        def get_text(self):
            """Эмулирует повтор в содержании и в двух местах основного текста."""
            return "1 Heating system"

    pages = Print([Print(), Print(), Print(), Print()])
    blocks = [dict(id="NTU0_1B0", text="1 Heating system")]
    anchors(pages, blocks)
    assert blocks[0]["page"] == 4
    blocks[0]["id"] = "absent"
    anchors(pages, blocks)
    assert blocks[0]["page"] == 3
