"""Регрессии второй итерации. Данные не зависят от закрытых документов."""

import json
from pathlib import Path

import pymupdf as pdf
import pytest
from docx import Document
from docx.oxml import parse_xml
from docx.oxml.ns import nsdecls, qn
from docx.shared import Mm

from application.autofill import sources
from application.supply import Snapshot, composition, positions
from domain.documentation import FORM, heading, normalize
from domain.observations import diameters, modes_for
from domain.regulations import choose_form, outline
from infrastructure.connections import tube
from infrastructure.studio_forms import grid
from infrastructure.studio_geometry import PT, read_stamp
from infrastructure.studio_inputs import PILOT, PROFILE, cad, text_page
from infrastructure.studio_publish import section_styles, verify_mark
from infrastructure.studio_rules import Audit, process_paragraphs, process_tables
from infrastructure.studio_verify import verify_body, verify_objects
from infrastructure.studio_word import gallery
from scripts.import_regulations import parse
from scripts.validate_regulations import build, unique, validate


def apply(text, **kwargs):
    """Возвращает результат последовательного применения правил."""
    for _, _, text in normalize(text, **kwargs):
        pass
    return text


@pytest.mark.parametrize(
    "source,result",
    [
        ("от 20 до 30 °С", "от 20 °С до 30 °С"),
        ("от -20 до +30 °С", "от минус 20 °С до плюс 30 °С"),
        ("от 10-20 мм", "от 10 до 20 мм"),
        ("1.2-3.4 мм", "от 1,2 до 3,4 мм"),
        ("-12.50 мм", "минус 12,50 мм"),
        (
            "Проект N87-1, Код изделия Ду15А, 120/155-16-2-АР1.5",
            "Проект N87-1, Код изделия Ду15А, 120/155-16-2-АР1.5",
        ),
        ("12.50 м3/час, 25%, №123", "12,50 м³/ч, 25 %, № 123"),
    ],
)
def test_repeat(source, result):
    """Проверяет точность, исключения и повторную обработку."""
    assert apply(source) == result
    assert apply(result) == result


def test_real_runs():
    """Контролирует границы участков форматирования и знаки в таблицах."""
    doc = Document()
    gallery(doc, False)
    a = Audit(dict(gost=True, brand=False, values={}, history=[], edits={}))
    a.unit = dict(id="0", role="text")
    p = doc.add_paragraph("от -20")
    p.add_run(" до +30 °С").bold = True
    cell = doc.add_table(rows=2, cols=1).cell(1, 0)
    cell.text = "-12.50 мм"
    formula = doc.add_paragraph("D = -12.50 мм")
    for _ in range(2):
        process_paragraphs(doc, a, False, True)
        process_tables(doc, a, False, True)
        assert p.text == "от минус 20 °С до плюс 30 °С"
        assert p.runs[-1].bold
        assert cell.text == "-12,50 мм"
        assert formula.text == "D = -12.50 мм"


def test_protected_runs():
    """Сохраняет поля, индексы и гиперссылку при двух проходах по абзацам и ячейкам."""
    doc = Document()
    gallery(doc, False)
    a = Audit(dict(gost=True, brand=False, values={}, history=[], edits={}))
    a.unit = dict(id="0", role="text")
    protected = []
    for target in (doc, doc.add_table(rows=2, cols=1).cell(1, 0)):
        for xml in (
            '<w:hyperlink w:anchor="ref"><w:r><w:t>№123</w:t></w:r></w:hyperlink>',
            '<w:fldSimple w:instr=" PAGE "><w:r><w:t>1</w:t></w:r></w:fldSimple>',
            '<w:r><w:rPr><w:vertAlign w:val="subscript"/></w:rPr><w:t>2</w:t></w:r>',
            '<w:r><w:rPr><w:vertAlign w:val="superscript"/></w:rPr><w:t>3</w:t></w:r>',
        ):
            p = target.add_paragraph("-12.50 мм ")
            element = parse_xml(f"<w:p {nsdecls('w')}>{xml}</w:p>")[0]
            p._p.append(element)
            protected.append((p, element, p.text))
    for _ in range(2):
        process_paragraphs(doc, a, False, True)
        process_tables(doc, a, False, True)
        for p, element, original in protected:
            assert p.text == original
            assert element.getparent() is p._p


def test_pdf_figure():
    """Проверяет перенос контуров без удвоения подписи."""
    with pdf.open() as pdfdoc:
        page = pdfdoc.new_page()
        page.insert_text((60, 65), "Description")
        page.draw_circle((110, 150), 40)
        page.draw_line((60, 150), (160, 150))
        page.insert_text((60, 230), "Figure 1")
        doc = Document()
        text_page(page, doc, [])
        assert len(doc.inline_shapes) == 1
        assert [p.text for p in doc.paragraphs if p.text] == ["Description", "Figure 1"]


ROOT = Path(__file__).resolve().parents[1]


def audit(**kwargs):
    """Подготавливает состояние без производственных данных."""
    req = dict(standard="2026", values={}, gost=True, brand=False, edits={}, history=[])
    a = Audit(req | kwargs)
    a.unit = dict(id="0", name="Тест", role="text", first=True, stamp=False, caption="Узел")
    return a


def blocked(a):
    """Выбирает только критические замечания."""
    return [i["code"] for i in a.items if i["level"].startswith("блок")]


@pytest.mark.parametrize(
    "od,wall,dn",
    [
        (159, "4,500", "150"),
        (159, "4.50", "150"),
        (159, "4", ""),
        (159, "", ""),
        (219, "6", "200"),
        (219.1, "6", ""),
        (133, "4", "125"),
        (273, "6", "250"),
        (57, "4", "50"),
        (89, "4", "80"),
    ],
)
def test_sizes(od, wall, dn):
    """Проверяет стенку, сортамент и приоритет прямой выноски."""
    d = dict(id="0", revision="1", pages=[dict(sheet=2)])
    rules = json.loads((ROOT / "assets/dn.json").read_text(encoding="utf-8"))
    line = dict(parameters=dict(pipe=dict(OD=od, wall=wall, text="Труба")))
    got = diameters(d, 1, line, rules)
    assert got["value"] == dn
    if od == 159 and dn:
        assert got["status"] == "auto"
        for sep in "xх×":
            assert tube.fullmatch(f"Ø159{sep}{wall}")
        line["DN"] = dict(source=dict(text="DN125"), basis="соседняя", value="125")
        assert diameters(d, 1, line, rules)["value"] == dn
        line["DN"]["basis"] = "прямая выноска"
        check = diameters(d, 1, line, rules)
        assert (
            check["status"] == "review" and check["value"] == "125" and len(check["options"]) == 2
        )


def test_modes_and_tkp():
    """Сопоставляет режимы по признаку и исключает нагрузку группы из вариантов."""

    def vals(a, b):
        """Создаёт две группы исходных свидетельств."""
        return [dict(regime=m, unit="u", value=v, text=v) for m, v in (("м.от.", b), ("от.", a))]

    d = dict(
        id="0",
        revision="1",
        pages=[dict(sheet=2)],
        mark=dict(text="ГВС"),
        schemes=[],
        media=[],
        clues=[],
    )
    s = dict(parameters=dict(Q=vals("12,013", "0,206"), T=vals("120", "74")[::-1]))
    b = dict(parameters=dict(T=vals("69", "41")))
    rows = modes_for(d, 1, s, b)
    assert [[v["value"] for v in row["sources"].values()] for row in rows] == [
        ["12,013", "120", "69"],
        ["0,206", "74", "41"],
    ]
    b["parameters"]["T"][0]["regime"] = "от."
    assert not modes_for(d, 1, s, b)
    tkp = dict(
        id="1",
        role="ТКП",
        revision="1",
        facts=[dict(kind="heat_load", system="ГВС", value="0.206", text="Q")],
    )
    _, ctx = sources(d, [tkp], "АТП/ГВС", "ГВС · ВАП")
    assert (
        ctx["heat_load"][0]["status"] == "context"
        and "недостоверна" in ctx["heat_load"][0]["reason"]
    )


def test_contract():
    """Проверяет импорт действующей позиции, отказы и ручной путь."""
    s = Snapshot((ROOT / "examples/supply.example.json").read_bytes())
    doc = s.document()
    doc["id"] = "1"
    assert s.read_order("wrong") is None and s.contracts("УЧ-001")[0].active
    assert s.positions("УЧ-001", "Учебный договор", "1")[0].serials[0] == "0001"
    assert len(composition([doc])) == 2
    doc["positions"][0]["active"] = False
    assert len(composition([doc])) == 1 and not composition([doc | dict(withheld=True)])
    header = ["Поз.", "Наименование", "Тип", "Кол-во", "Ед. изм."]
    pos = positions([header, ["03", "Грязевик", "ГР", "20", "шт."]], "Договор № УЧ-5", page=1)
    assert pos[0]["contract"] == "УЧ-5" and pos[0]["kind"] == "filter" and pos[0]["quantity"] == 20
    assert not positions([["6", "Кол-во"]], "Допускается частичная поставка 6 штук")
    with pytest.raises(ValueError):
        Snapshot(b'{"version":"1","link":"x"}')


@pytest.mark.parametrize(
    "role,style,standalone,first,following",
    [
        ("text", "", False, 5, 6),
        ("spec", "", True, 3, 6),
        ("drawing", "drawing", False, 3, 3),
        ("drawing", "identical", False, 3, 6),
        ("drawing", "sketch", False, 5, 6),
        ("drawing", "product", False, 4, 6),
    ],
)
def test_form_grid(role, style, standalone, first, following):
    """Проверяет покрытие площади, размеры и повторную сборку таблиц."""
    a = audit()
    u = a.unit | dict(role=role, drawing_kind=style, standalone=standalone)
    for index, f in [(True, first), (False, following)]:
        assert choose_form(PILOT, u, index, not standalone) == f
        items = grid(f, {}, u)
        h = {3: 55, 4: 55, 5: 40, 6: 15}[f]
        assert sum((b - x) * (d - y) for x, y, b, d, _, _ in items) == 185 * h
        assert max(i[2] for i in items) == 185 and max(i[3] for i in items) == h
    doc = Document()
    gallery(doc, False)
    sec = doc.sections[0]
    sec.page_width, sec.page_height = Mm(210), Mm(297)
    for _ in range(2):
        section_styles(doc, [u], a, 1)
        for foot, form in [(sec.first_page_footer, first), (sec.footer, following)]:
            assert len(foot.tables) == 1
            tab = foot.tables[0]
            assert tab._tbl.tblPr.find(qn("w:tblW")).get(qn("w:w")) == str(Mm(185).twips)
            assert all(row.height_rule == 2 for row in tab.rows)
            assert (
                abs(sum(row.height.mm for row in tab.rows) - {3: 55, 4: 55, 5: 40, 6: 15}[form])
                < 0.15
            )
    a.req["gost"] = False
    other = Document()
    section_styles(other, [u], a, 1)
    assert not other.sections[0].footer.tables


def test_sheet_is_not_physical_page():
    """Различает номер документа и произвольную цифру на странице."""
    with pdf.open() as d:
        for i in range(5):
            page = d.new_page()
        page.insert_text((230, 260), "5")
        page.draw_rect((440, 765, 579, 815))
        page.insert_text(
            (493, 782),
            "Лист",
            fontname="tektur",
            fontfile=str(ROOT / "assets/studio/tektur-tight-400.ttf"),
        )
        page.insert_text((500, 798), "4")
        m = read_stamp(page)
        assert m["found"] and m["number"] == 4
        a = audit()
        verify_mark(m, 5, a, 5)
        assert "ВЕД-05" in blocked(a)
        a = audit()
        verify_mark(m, 4, a, 5)
        assert not blocked(a)
        blank = read_stamp(d[0])
        assert not blank["found"] and blank["number"] is None
        verify_mark(blank, 1, a, 1)
        assert blocked(a)


def test_profile_conditions():
    """Проверяет зависимость заголовков от раздела и типа объекта."""
    label = "2.1 Объемно-планировочные и архитектурные решения"
    assert [
        heading(label, "Normal", PROFILE["profiles"], code) for code in ["А-АР", "А-АРХ", "А-ТМ"]
    ] == [1, 2, 2]
    items = outline(
        PILOT, "nonproduction", {"kind": "ПД", "code": "А-АР"}, [label, "Отделка помещений"]
    )
    assert {"найдено", "неприменимо", "пропущено в заголовках", "решение проектировщика"} == {
        i["status"] for i in items
    }
    assert len(outline(PILOT, "linear", {"kind": "ПД"}, [])) == 10
    assert not outline(PILOT, "linear", {"kind": "РД"}, [])
    assert PILOT["layers"]["drawing"] == [True, False]
    assert PILOT["layers"]["offer"] == [False, True]


def test_registry(tmp_path):
    """Сверяет воспроизводимость и отказ при ошибке конфигурации."""
    one = build()
    assert one == build()
    with pytest.raises(ValueError):
        unique([("x", 1), ("x", 2)])
    one["rules"]["ВЕД-05"]["handler"] = "unknown"
    with pytest.raises(ValueError):
        validate(one["rules"], PILOT)
    sample = r"{\rtf1\ansi\ansicpg1251 \'c0\u1041?\par\trowd\intbl x\cell y\cell\row}"
    text, rows, _, issues = parse(sample.encode(), tmp_path)
    assert "АБ" in text and rows[0]["cells"] == ["x", "y"] and not issues


def test_spec_repair():
    """Оставляет данные в соответствующих графах после восстановления структуры."""
    d = Document()
    gallery(d, False)
    t = d.add_table(rows=2, cols=8)
    for i, k in enumerate([1, 0, 2, 3, 5, 6, 7, 8]):
        t.cell(0, i).text = FORM[k]
        t.cell(1, i).text = f"Данные{k}"
    for enabled in [False, True, True]:
        a = audit(repairSpec=enabled)
        a.unit["role"] = "spec"
        process_tables(d, a, False, True)
        assert ("СПЕЦ-01" in blocked(a)) != enabled
        if enabled:
            assert len(t.columns) == 9
            assert [c.text for c in t.rows[1].cells] == [
                f"Данные{i}" if i != 4 else "—" for i in range(9)
            ]


def test_zone_and_formula():
    """Не засчитывает постороннюю ячейку как заголовок и проверяет формулу."""
    with pdf.open() as result:
        p = result.new_page()
        p.insert_text((50, 80), "Heading")
        p.insert_text((50, 110), "Table", fontname="hebo")
        a = audit()
        verify_body(p, a.unit, [dict(text="Heading", level=1, editable=True)], a, None)
        assert "ШРИФТ-01" in blocked(a)
        d = Document()
        d.add_paragraph()._p.append(
            parse_xml("<m:oMath " + nsdecls("m") + "><m:r><m:t>x</m:t></m:r></m:oMath>")
        )
        verify_objects(d, result, [{"role": "text"}], a)
        assert "СВЕРКА-01" in blocked(a)
        p.insert_text((50, 130), "x")
        b = audit()
        verify_objects(d, result, [{"role": "text"}], b)
        assert not blocked(b)


def test_cad_mm(tmp_path):
    """Измеряет длину печатного отрезка и размер листа в миллиметрах."""
    import ezdxf

    doc = ezdxf.new()
    paper = doc.layouts.get("Layout1")
    paper.page_setup(size=(420, 297), margins=(5, 5, 5, 5), units="mm", scale=(1, 1))
    paper.add_line((15, 35), (115, 35))
    paper.add_lwpolyline([(10, 10), (10, 100), (210, 100), (210, 10)], close=True)
    file = tmp_path / "test.dxf"
    doc.saveas(file)
    target, note = cad(file, tmp_path)
    assert "1:1" in note
    with pdf.open(target) as d:
        assert abs(d[0].rect.width / PT - 420) < 0.3
        assert any(
            abs(abs(item[1].x - item[2].x) / PT - 100) < 0.2
            for path in d[0].get_drawings()
            for item in path["items"]
            if item[0] == "l"
        )
