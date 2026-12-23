"""Положительный, выключенный и повторный прогон по артефактам 75 исходных правил."""

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH as Align
from docx.shared import Mm
from test_studio_rules import audit, body

from domain.documentation import LABELS
from infrastructure.studio_publish import register, section_styles
from infrastructure.studio_rules import REGISTRY, RULES, process_paragraphs, process_tables
from infrastructure.studio_word import gallery, title


def structures(d):
    """Фиксирует результат применения правил по оформлению абзацев и таблиц."""
    p = d.paragraphs
    t = d.tables[0]
    h = d.styles["Heading 1"]
    val = p[7].text
    header = t.cell(0, 0).paragraphs[0]
    f = p[0].style.font
    checks = {
        "ТЕК-01": f.bold
        and d.styles["Normal"].font.size
        and f.size.pt > d.styles["Normal"].font.size.pt,
        "ТЕК-02": h.paragraph_format.left_indent is not None
        and abs(h.paragraph_format.left_indent.mm - 12.5) < 0.02,
        "ТЕК-03": p[0].text == "1 Общие положения",
        "ТЕК-04": h.paragraph_format.space_before and h.paragraph_format.space_before.pt == 12,
        "ТЕК-07": p[2].text == "часть;"
        and p[3].text == "конец."
        and p[2].style.name == "List Bullet",
        "ТЕК-08": p[5].text.startswith("где ") and p[5].paragraph_format.first_line_indent == 0,
        "ТЕК-10": d.styles["Normal"].paragraph_format.alignment == Align.JUSTIFY,
        "СНД-02": any(v.text == "ГОСТ Р 70628.2-2025" for v in p),
        "СНД-05": any(v.text == "Постановление № 87" for v in p),
        "СОК-01": p[14].text == "Обозначения и сокращения"
        and p[16].text == "Термины и определения",
        "ТАБ-01": p[-1].text.startswith("Т а б л и ц а") and p[-1].style.name == "Caption",
        "ТАБ-02": "1 — Контроль" in p[-1].text,
        "ТАБ-03": t.cell(2, 0).paragraphs[0].style.name == "Table Text"
        and d.styles["Table Text"].font.size.pt == 10,
        "ТАБ-04": header.runs[0].bold and header.alignment == Align.CENTER,
        "ТАБ-05": t.cell(2, 0).paragraphs[0].alignment == Align.CENTER,
        "ТАБ-06": t.cell(1, 0).paragraphs[0].runs[0].underline,
        "ТАБ-07": bool(t.rows[0]._tr.xpath("./w:trPr/w:tblHeader")),
        "ТАБ-08": t.cell(2, 1).text == "—",
        "ТАБ-10": bool(header._p.xpath("./w:pPr/w:suppressAutoHyphens")),
        "ТАБ-12": header.text == "Показатель",
    }
    for i, token in enumerate(
        [
            " мм",
            "м³",
            "5 %",
            "№ 87",
            "плюс",
            "20 °С до плюс 35 °С",
            "120×220",
            "от 1 до 3 мм",
            "12,50",
            "DN50",
            "CH4",
            "",
            "³/ч",
        ],
        1,
    ):
        if token:
            checks[f"ЧИС-{i:02}"] = token in val
    return checks


def forms(active):
    """Сверяет настоящие графы, подписи, область рамки и перечень по таблицам, без чтения журнала."""
    v = {k: "Запись" for k in LABELS}
    v.update(
        date="23.12.26",
        volume="2",
        stage="Этап 3",
        object="Корпус Зона 9 Книга 7",
        section="Общеплощадочные работы",
        building="Блок",
        code="А-01",
        kind="Проектная документация",
        approval="Автор",
        copy="",
    )
    a = audit(active, v)
    a.req["standard"] = "2026"
    u = dict(
        id="0",
        name="Тест",
        first=True,
        role="drawing",
        sheet="1",
        caption="План",
        stamp=False,
        code="А-01",
        count=2,
    )
    d = Document()
    gallery(d, False)
    sec = d.sections[0]
    sec.page_width = Mm(210)
    sec.page_height = Mm(297)
    section_styles(d, [u], a, 2)
    if not active:
        assert not sec.first_page_footer.tables and not sec.header._element.xpath(".//w:pict")
        return {}
    first = sec.first_page_footer
    tab = first.tables[0]
    rows = [row.cells[0].text for row in tab.rows]
    values = [p.text for r in tab.rows for c in r.cells for p in c.paragraphs]
    other = Document()
    gallery(other, False)
    section_styles(other, [dict(u, role="text", standalone=True, count=1, sheet="")], a, 1)
    first_text = other.sections[0].first_page_footer
    single = first_text.tables[0]
    reg = register([u, dict(u, sheet="2")], a)
    table = reg.tables[0]
    cover = Document()
    gallery(cover, False)
    title(cover, v)
    text = "\n".join(p.text for p in cover.paragraphs)
    kind = next(p for p in cover.paragraphs if p.text == v["kind"].upper())
    return {
        "ТИТ-01": all(v[k] in text for k in ("org", "section", "code", "stage", "object")),
        "ТИТ-02": "СОГЛАСОВАНО" in text and v["agreeDate"] in text,
        "ТИТ-03": "УТВЕРЖДАЮ" in text and "Автор" in text,
        "ТИТ-04": "Для служебного пользования" in text and "Экз. № ____" in text,
        "ТИТ-05": "Том 2" in text,
        "ТИТ-06": kind.runs[0].bold and kind.runs[0].font.size.pt == 15,
        "ОСН-01": "23.12.26" in values and bool(tab._tbl.xpath(".//w:spacing[@w:val='-5']")),
        "ОСН-02": rows[-2:] == ["Н. контр.", "ГИП"],
        "ОСН-03": rows[5:8] == ["Разраб.", "Проверил", "Рук. гр."],
        "ОСН-04": "Корпус · Этап 3" in values,
        "ОСН-05": first.paragraphs[-1].text == "Формат А4",
        "ОСН-06": len(single.rows) == 11,
        "ОСН-07": len(tab.rows) == 11 and len(sec.footer.tables[0].rows) == 11,
        "ОСН-08": "2" in values
        and "2" not in [c.text for r in sec.footer.tables[0].rows for c in r.cells],
        "ОСН-09": not single._tbl.xpath(".//w:instrText"),
        "ОСН-10": "Блок" not in values,
        "ОСН-11": "План" in values,
        "ОСН-12": "Н. контр." in values,
        "ОСН-13": "П" in values and "А-01" in values,
        "ОСН-14": not reg.paragraphs,
        "ОСН-16": len(sec.first_page_header._element.xpath(".//w:pict")) == 7,
        "ВЕД-01": table.cell(0, 1).text == "Листы графической части",
        "ВЕД-02": len(table.rows) == 3 and table.cell(1, 0).text == "А-01",
        "ВЕД-03": table.cell(1, 2).text == "2 л.",
        "ВЕД-04": table.cell(2, 0).text == "Всего" and table.cell(2, 2).text == "2 л.",
    }


def test_automatic():
    """Проверяет и повторный проход по уже оформленной ТЧ без накопления правок."""
    required = {k for k in RULES if REGISTRY[k]["action"] == "исправляет автоматически"}
    raw, _ = body(False)
    assert not forms(False)
    disabled = structures(raw)
    doc, _ = body(True)
    for _ in range(2):
        checks = structures(doc) | forms(True)
        assert required == checks.keys()
        assert not [k for k in checks if not checks[k]]
        assert not [k for k in disabled if disabled[k]]
        before = [p.text for p in doc.paragraphs]
        a = audit(True)
        process_paragraphs(doc, a, False, True)
        process_tables(doc, a, False, True)
        a.finish()
        assert before == [p.text for p in doc.paragraphs]
