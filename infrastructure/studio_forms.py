"""Формы СПДС 2026. Сетка задаётся в миллиметрах, результат остаётся таблицей Word."""

import re
from collections import defaultdict

from docx import Document
from docx.enum.table import (
    WD_CELL_VERTICAL_ALIGNMENT as VA,
)
from docx.enum.table import (
    WD_ROW_HEIGHT_RULE as Height,
)
from docx.enum.table import (
    WD_TABLE_ALIGNMENT,
)
from docx.enum.text import WD_ALIGN_PARAGRAPH as Align
from docx.oxml import parse_xml
from docx.shared import Mm, Pt

from domain.documentation import SIGNERS
from domain.regulations import choose_form
from infrastructure.studio_inputs import PILOT
from infrastructure.studio_word import field, gallery, page_format, put, xml


def compact(p, size=8):
    """Задаёт независимые от основного текста параметры реквизита."""
    p.style = "Реквизиты"
    p.alignment = Align.CENTER
    fmt = p.paragraph_format
    fmt.first_line_indent = fmt.left_indent = fmt.right_indent = Mm(0)
    fmt.space_before = fmt.space_after = Pt(0)
    fmt.keep_with_next = fmt.keep_together = False
    fmt.line_spacing = Pt(size + 1)
    for r in p.runs:
        r.font.name = "Liberation Serif"
        r.font.size = Pt(size)
        r.bold = False
    return p


def fixed(table, widths):
    """Фиксирует ширины, внутренние отступы и толщину линий."""
    table.alignment = WD_TABLE_ALIGNMENT.RIGHT
    table.autofit = False
    props = table._tbl.tblPr
    put(props, "tblW", w=Mm(sum(widths)).twips, type="dxa")
    put(props, "tblInd", w=0, type="dxa")
    space = xml("tblCellMar")
    edges = xml("tblBorders")
    for side in ("left", "top", "right", "bottom", "insideH", "insideV"):
        edges.append(
            xml(side, val="single", sz=6 if not side.startswith("inside") else 4, color="000000")
        )
        if not side.startswith("inside"):
            space.append(xml(side, w=0, type="dxa"))
    props.extend([space, edges])
    for col, w in zip(table.columns, widths):
        col.width = Mm(w)
    for row in table.rows:
        put(row._tr.get_or_add_trPr(), "cantSplit")
        for cell, w in zip(row.cells, widths):
            cell.width = Mm(w)
            cell.vertical_alignment = VA.CENTER
    return table


def frame(head, section):
    """Рамка и графы 20–22 относительно листа. У отступа pgBorders есть предел 31 пт."""
    f = PILOT["frame"]
    w = section.page_width.mm - f["left"] - f["right"]
    h = section.page_height.mm - f["top"] - f["bottom"]
    p = head.paragraphs[0]

    def rect(x, y, width, height, label=""):
        """Помещает графу относительно абсолютного начала листа."""
        style = "position:absolute;mso-position-horizontal-relative:page;mso-position-vertical-relative:page;z-index:-10;"
        style += f"margin-left:{Mm(x).pt:.3f}pt;margin-top:{Mm(y).pt:.3f}pt;width:{Mm(width).pt:.3f}pt;height:{Mm(height).pt:.3f}pt"
        box = parse_xml(
            f'<v:rect xmlns:v="urn:schemas-microsoft-com:vml" style="{style}" filled="f" strokecolor="black" strokeweight="0.7pt"/>'
        )
        if label:
            box.append(
                parse_xml(
                    '<v:textbox xmlns:v="urn:schemas-microsoft-com:vml" style="layout-flow:vertical-ideographic;mso-layout-flow-alt:bottom-to-top" inset="0,0,0,0"><w:txbxContent xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:p><w:pPr><w:jc w:val="center"/></w:pPr><w:r><w:rPr><w:sz w:val="14"/></w:rPr><w:t>'
                    + label
                    + "</w:t></w:r></w:p></w:txbxContent></v:textbox>"
                )
            )
        pic = xml("pict")
        pic.append(box)
        p.add_run()._r.append(pic)

    rect(f["left"], f["top"], w, h)
    bottom = f["top"] + h
    for height, label in [(25, "Инв. № подл."), (35, "Подп. и дата"), (25, "Взам. инв. №")]:
        bottom -= height
        rect(f["left"] - 12, bottom, 5, height, label)
        rect(f["left"] - 7, bottom, 7, height)


def grid(form, values, part):
    """Ячейки (левая, верхняя, правая, нижняя, текст, графа)."""
    height = {3: 55, 4: 55, 5: 40, 6: 15}[form]
    y = height - (35 if form in (3, 4) else 30 if form == 5 else 5)
    items = []

    def add(x, y, end, bottom, value="", key=""):
        """Регистрирует прямоугольник одной графы."""
        items.append((x, y, end, bottom, value, key))

    x = [0, 10, 20, 30, 40, 55, 65]
    for top in range(0, y + 1, 5):
        for j, label in enumerate(["Изм.", "Кол.уч.", "Лист", "№ док.", "Подп.", "Дата"]):
            add(x[j], top, x[j + 1], top + 5, label if top == y else "")
    if form != 6:
        names = ["Разраб.", "Проверил", "Рук. гр.", "Н. контр.", "ГИП"]
        keys = list(SIGNERS)
        if form != 5:
            names.insert(3, "")
            keys.insert(3, "")
        for i, (label, key) in enumerate(zip(names, keys)):
            t = y + 5 * (i + 1)
            for x1, x2, v in [
                (0, 20, label),
                (20, 40, values.get(key, "")),
                (40, 55, ""),
                (55, 65, values.get("date", "") if key else ""),
            ]:
                add(x1, t, x2, t + 5, v)
    code = part.get("code") or values.get("code", "")
    name = part.get("caption", "")
    kind = values.get("kind", "").lower()
    stage = (
        "П"
        if kind.startswith(("проект", "пд"))
        else "Р"
        if kind.startswith(("рабоч", "рд"))
        else "ОИ"
        if "инвестиц" in kind
        else ""
    )
    if form == 6:
        add(65, 0, 175, 15, code, "code")
        add(175, 0, 185, 7, "Лист")
        add(175, 7, 185, 15, "", "sheet")
    else:
        add(65, 0, 185, 10 if form == 3 else 15, code, "code")
        if form == 3:
            obj = re.sub(
                r"\b(?:книга|зона)\s*№?\s*\d+(?:\.\d+)*", "", values.get("object", ""), flags=re.I
            ).strip(" .,—-")
            add(65, 10, 185, 25, " · ".join(filter(None, [obj, values.get("stage")])))
            add(
                65,
                25,
                135,
                40,
                ""
                if "общеплощад" in values.get("section", "").lower()
                else values.get("building", ""),
            )
            add(65, 40, 135, 55, name)
        elif form == 4:
            add(65, 15, 135, 40, name)
            add(65, 40, 135, 55, part.get("material", ""))
        else:
            add(65, 15, 135, 40, name)
        top = 25 if form == 3 else 15
        headings = ["Стадия", "Масса", "Масштаб"] if form == 4 else ["Стадия", "Лист", "Листов"]
        for i, label in enumerate(headings):
            x1, x2 = [135, 150, 165, 185][i : i + 2]
            add(x1, top, x2, top + 5, label)
            v = (
                [stage, part.get("mass", ""), part.get("scale", "")]
                if form == 4
                else [stage, "", ""]
            )
            add(
                x1,
                top + 5,
                x2,
                height - (20 if form == 4 else 15),
                v[i],
                "" if form == 4 else ["", "sheet", "count"][i],
            )
        if form == 4:
            add(135, 35, 155, 40, "Лист ", "sheet")
            add(155, 35, 185, 40, "Листов ", "count")
        add(135, height - 15, 185, height - 10)
        add(135, height - 10, 185, height, values.get("org", ""))
    return items


def number(p, part, offset, first):
    """Номер физической страницы в PAGEREF остаётся сквозным."""
    if part.get("count") == 1:
        return
    field(p, "PAGE", part.get("start", 1) - offset)


def stamp(foot, section, values, part, first, form, audit):
    """Строит основную надпись фиксированной высоты и контроль переполнения."""
    items = grid(form, values, part)
    xs = sorted({n for a, _, b, _, _, _ in items for n in (a, b)})
    ys = sorted({n for _, a, _, b, _, _ in items for n in (a, b)})
    widths = [b - a for a, b in zip(xs, xs[1:])]
    table = fixed(foot.add_table(rows=len(ys) - 1, cols=len(widths), width=Mm(185)), widths)
    # Не оставляем пустую строку над таблицей.
    before = foot.paragraphs[0]._p
    foot._element.remove(before)
    for row, t, b in zip(table.rows, ys, ys[1:]):
        row.height_rule = Height.EXACTLY
        row.height = Mm(b - t)
    cells = table._cells

    def cell(x, y):
        """Обращается к координатам исходной сетки до объединений."""
        return cells[y * len(widths) + x]

    for x, y, end, bottom, text, key in items:
        c = cell(xs.index(x), ys.index(y))
        last = cell(xs.index(end) - 1, ys.index(bottom) - 1)
        if last is not c:
            c = c.merge(last)
        c.width = Mm(end - x)
        c.vertical_alignment = VA.CENTER
        p = c.paragraphs[0]
        if text:
            p.add_run(text)
        if key == "sheet":
            number(p, part, part.get("offset", 0), first)
        if key == "count" and first:
            p.add_run(str(part.get("count", 1)))
        size = 7 if end - x <= 20 else 9 if key == "code" else 8
        compact(p, size)
        if x == 55 and text == values.get("date") and p.runs:
            put(p.runs[0]._r.get_or_add_rPr(), "spacing", val=-5)
        if key in ("count", "sheet"):
            put(c._tc.get_or_add_tcPr(), "noWrap")
        if (
            len(text) > 1
            and sum(max(1, len(line) * size * 0.195 / (end - x)) for line in text.splitlines())
            > (bottom - y) / ((size + 1) * 0.353) + 0.15
        ):
            audit.issue(
                "ОСН-04",
                f"Форма {form}, {x}×{y} мм",
                f"Проверьте длину значения «{text[:65]}». Уточните реквизит.",
                True,
            )
    p = foot.add_paragraph()
    p.add_run("Формат " + page_format(section))
    compact(p, 7)
    p.alignment = Align.RIGHT
    p.paragraph_format.right_indent = Mm(10)


def apply_form(section, part, v, first, head, foot, audit, first_section):
    """Размещает рамку и подходящую надпись раздела."""
    initial = first and first_section and part["first"]
    with_title = not part.get("standalone")
    form = choose_form(PILOT, part, initial, with_title)
    if first and first_section:
        part["form"] = form
    frame(head, section)
    stamp(foot, section, v, part, initial, form, audit)


def parts_map(docs):
    """Отдельный исходный файл — отдельная позиция. Страницы одного PDF группируются."""
    seen = set()
    for part, _ in docs:
        group = (
            part["id"]
            if "restored" in part
            else "drawing"
            if part["role"] == "drawing" and part.get("code")
            else part["id"].split("_")[0],
            part["role"],
            part.get("code", ""),
            part.get("drawing_kind", ""),
        )
        part.update(group=group, first=group not in seen)
        seen.add(group)


def page_numbers(sections, names, total):
    """Вычисляет номера по измеренным границам самостоятельных документов."""
    starts = []
    seen = set()
    for part in sections:
        if part["id"] in seen:
            continue
        pos = names.get(f"NTUnit{len(seen)}", {}).get("page", -1)
        if pos < 0:
            return False
        starts.append((pos, part))
        seen.add(part["id"])
    sizes = defaultdict(int)
    for (pos, part), end in zip(starts, [i for i, _ in starts[1:]] + [total]):
        sizes[part["group"]] += end - pos
    used = defaultdict(int)
    for (pos, part), end in zip(starts, [i for i, _ in starts[1:]] + [total]):
        group = part["group"]
        part.update(start=pos + 1, offset=pos - used[group], count=sizes[group])
        used[group] += end - pos
    return True


def record_table(doc, widths, labels, records):
    """Оформляет ведомость с повторяющейся головкой."""
    table = fixed(doc.add_table(rows=len(records) + 1, cols=len(widths)), widths)
    for i, (row, values) in enumerate(zip(table.rows, [labels] + records)):
        row.height = Mm(8 if i else 15)
        if not i:
            put(row._tr.get_or_add_trPr(), "tblHeader")
        for c, text in zip(row.cells, values):
            p = c.paragraphs[0]
            p.add_run(text)
            compact(p, 10)
    return table


def composition(req):
    """Составляет ведомость томов по введённым строкам."""
    doc = Document()
    gallery(doc, False)
    doc.sections[0].page_width, doc.sections[0].page_height = Mm(210), Mm(297)
    v = req["values"]
    rows = [line.split("|") for line in req["volumes"].splitlines() if line.strip()]
    record_table(
        doc, [15, 60, 90, 20], ["Номер тома", "Обозначение", "Наименование", "Примечание"], rows
    )
    base = req.get("baseCode") or v.get("code", "").rsplit("-", 1)[0]
    return dict(
        id="composition",
        name="Состав ПД",
        caption="Состав проектной документации",
        role="composition",
        code=base + "-СП",
        sheet="",
    ), doc


def volume_table(doc, docs, v):
    """Форма 2 с отдельным полем перехода на начало каждого документа."""
    groups = [(i, u) for i, (u, _) in enumerate(docs) if u["first"] and u["role"] != "title"]
    if len(groups) < 2:
        return []
    code = v.get("code", "")
    records = [[code + "-С", "Содержание тома " + v.get("volume", ""), ""]]
    for _, part in groups:
        records.append([part.get("code") or code, part["caption"], ""])
    records.append(["", "Всего листов", ""])
    table = record_table(doc, [60, 95, 30], ["Обозначение", "Наименование", "Примечание"], records)
    put(table._tbl.tblPr, "tblCaption", val="NTVolume")
    entries = []
    for row, (i, u) in zip(table.rows[2:], groups):
        key = f"NTUnit{i + 1}"
        label = u["caption"]
        p = row.cells[1].paragraphs[0]
        p.clear()
        link = xml("hyperlink", anchor=key, history="1")
        p._p.append(link)
        link.append(p.add_run(label + " · стр. ")._r)
        field(p, "PAGEREF " + key + r" \h", 1, link)
        compact(p, 10)
        entries.append(
            dict(
                id=key,
                text=label,
                place="Содержание тома",
                level=0,
                unit=u["id"],
                editable=False,
                volume=True,
            )
        )
    return entries


def refresh(doc, sections, audit):
    """Обновляет только изменившиеся колонтитулы после измерения пагинации."""
    for table in doc.tables:
        if not table._tbl.xpath("./w:tblPr/w:tblCaption[@w:val='NTVolume']"):
            continue
        unique = {p["id"]: p for p in sections if p["first"] and p["role"] != "title"}
        for row, u in zip(table.rows[1:], unique.values()):
            text = f"{u['count']} л."
            change = u.get("change") or (audit.v.get("correction") if u["role"] == "toc" else "")
            if change:
                text += " Изм. " + change
            p = row.cells[-1].paragraphs[0]
            p.text = text
            compact(p, 9)
        p = table.rows[-1].cells[-1].paragraphs[0]
        p.text = str(sum(u["count"] for u in unique.values()))
        compact(p, 10)
    seen = set()
    for section, part in zip(doc.sections, sections):
        if not part.get("form"):
            continue
        audit.unit = part
        if part["id"] not in seen:
            first_number = part["start"] - part["offset"]
            if part["role"] == "drawing" and part.get("sheet", "").isdigit():
                first_number = int(part["sheet"])
            put(section._sectPr, "pgNumType", start=first_number)
        for first, foot in [(True, section.first_page_footer), (False, section.footer)]:
            initial = first and part["id"] not in seen and part["first"]
            form = choose_form(PILOT, part, initial, not part.get("standalone"))
            for table in foot.tables:
                table._tbl.getparent().remove(table._tbl)
            foot.paragraphs[0].clear()
            stamp(foot, section, audit.v, part, initial, form, audit)
        seen.add(part["id"])
    audit.unit = {}
