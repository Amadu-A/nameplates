"""Галерея Word, поля, формы и региональные колонтитулы."""

import re
from uuid import uuid4

from docx.enum.style import WD_STYLE_TYPE as ST
from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT as VA
from docx.enum.table import WD_ROW_HEIGHT_RULE
from docx.enum.text import WD_ALIGN_PARAGRAPH as Align
from docx.enum.text import WD_TAB_ALIGNMENT, WD_TAB_LEADER
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.opc.packuri import PackURI
from docx.opc.part import Part
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import qn
from docx.shared import Mm, Pt, RGBColor
from lxml import etree

from domain.documentation import LABELS, SIGNERS
from infrastructure.studio_inputs import ASSETS, PROFILE

BLUE = "3672A5"
NT = "НТ Основной текст"
HEADINGS = ["НТ Заголовок", "НТ Подзаголовок", "НТ Подзаголовок 2", "НТ ПодПодЗаголовок"]
DISPLAY = "Tektur Tight"
BODY = "Tahoma"
PRINT = "Liberation Serif"
DIGITS = "НТ цифры"


def xml(local, **attrs):
    """Формирует элемент WordprocessingML с квалифицированными атрибутами."""
    tag = OxmlElement("w:" + local)
    for k, v in attrs.items():
        tag.set(qn("w:" + k), str(v))
    return tag


def put(node, name, **attrs):
    """Заменяет одиночное свойство с сохранением соседних элементов."""
    for old in node.findall(qn("w:" + name)):
        node.remove(old)
    child = xml(name, **attrs)
    node.append(child)
    return child


def embed(doc):
    """Встраивает разрешённые начертания OFL в формате Word obfuscated font."""
    part = doc.part.part_related_by(RT.FONT_TABLE)
    tree = parse_xml(part.blob)
    for elem in tree.findall(qn("w:font")):
        if elem.get(qn("w:name")) == DISPLAY:
            if elem.find(qn("w:embedBold")) is not None:
                return
            tree.remove(elem)
    font = xml("font", name=DISPLAY)
    tree.append(font)
    for weight, attr in [(400, "embedRegular"), (700, "embedBold")]:
        key = uuid4()
        data = bytearray((ASSETS / f"tektur-tight-{weight}.ttf").read_bytes())
        for i in range(32):
            data[i] ^= key.bytes[15 - i % 16]
        item = Part(
            PackURI(f"/word/fonts/nt{weight}.odttf"),
            "application/vnd.openxmlformats-officedocument.obfuscatedFont",
            bytes(data),
            doc.part.package,
        )
        link = part.relate_to(item, RT.FONT)
        put(font, attr, fontKey="{" + str(key).upper() + "}").set(qn("r:id"), link)
    part._blob = etree.tostring(tree, xml_declaration=True, encoding="UTF-8", standalone=True)


def numbering(doc, bullet, brand, nested=False):
    """Привязывает стиль к реальной нумерации Word с отдельным оформлением маркера."""
    root = doc.part.numbering_part.element
    aid = (
        max([int(n.get(qn("w:abstractNumId"))) for n in root.findall(qn("w:abstractNum"))] + [-1])
        + 1
    )
    abstract = xml("abstractNum", abstractNumId=aid)
    lvl = xml("lvl", ilvl=0)
    lvl.append(xml("start", val=1))
    lvl.append(xml("numFmt", val="bullet" if bullet else "decimal"))
    lvl.append(xml("lvlText", val=("•" if brand else "-") if bullet else "%1."))
    lvl.append(xml("lvlJc", val="left"))
    props = put(lvl, "pPr")
    put(props, "ind", left=1276 if nested else 993, hanging=284)
    rp = put(lvl, "rPr")
    put(rp, "rFonts", ascii=BODY if bullet else DISPLAY, hAnsi=BODY if bullet else DISPLAY)
    put(rp, "color", val=BLUE if brand else "000000")
    put(rp, "sz", val=20 if bullet else 32)
    abstract.append(lvl)
    root.insert(0, abstract)
    return root.add_num(aid).numId


def gallery(doc, brand, active=True):
    """Выставляет уровни только у заголовков. Строки содержания имеют явную гарнитуру."""
    styles = doc.styles
    specs = {
        "Normal": (12, False),
        "Title": (18, True),
        "TOC Heading": (14, True),
        "Caption": (10, False),
        "List Bullet": (12, False),
        "Table Text": (10, False),
        "Table Head": (10, True),
        "Quote": (12, False),
        **{f"Heading {i + 1}": (sz, i < 3) for i, sz in enumerate([15, 14, 12, 12])},
        "НТ Основной заголовок": (28, True),
        "НТ Второй заголовок титула": (18, True),
        NT: (10, False),
        "НТ точки": (10, False),
        "НТ точки под точками": (10, False),
        DIGITS: (16, False),
        **{k: (v, True) for k, v in zip(HEADINGS, [20, 16, 16, 10])},
        **{f"TOC {i}": (10 if brand else 12, False) for i in range(1, 4)},
        "Реквизиты": (8, False),
    }
    for index, (name, (size, bold)) in enumerate(specs.items()):
        char = name == DIGITS
        if name in styles:
            style = styles[name]
            if not active:
                style.hidden = False
                style.quick_style = True
                continue
        else:
            style = styles.add_style(name, ST.CHARACTER if char else ST.PARAGRAPH)
        style.hidden = False
        style.quick_style = True
        style.priority = index + 1
        toc = name.startswith("TOC ")
        nt = name.startswith("НТ ")
        display = nt and name in HEADINGS[:3] + [DIGITS, "НТ Основной заголовок"]
        heading = name in HEADINGS or name.startswith("Heading ")
        for child in list(style.element):
            if child.tag in [qn("w:" + s) for s in ["pPr", "rPr", "link", "basedOn", "next"]]:
                style.element.remove(child)
        if not char:
            if name != "Normal" and not toc:
                style.base_style = styles["Normal"]
            style.next_paragraph_style = styles[NT if nt and NT in styles else "Normal"]
            fmt = style.paragraph_format
            fmt.alignment = (
                Align.CENTER
                if name
                in (
                    "Table Head",
                    "Title",
                    "TOC Heading",
                    "НТ Основной заголовок",
                    "НТ Второй заголовок титула",
                )
                else Align.JUSTIFY
                if name in ("Normal", NT)
                else Align.LEFT
            )
            fmt.first_line_indent = Mm(12.5 if name in ("Normal", NT) else 0)
            fmt.space_after = Pt(6 if heading or name in (NT, "Normal", "TOC Heading") else 0)
            fmt.space_before = Pt(12 if heading or name == "НТ Основной заголовок" else 0)
            fmt.line_spacing = 1.15 if name == "Normal" else 1.0
            fmt.keep_with_next = heading or name in ("Caption", "TOC Heading")
            if heading:
                level = HEADINGS.index(name) if nt else int(name[-1]) - 1
                fmt.left_indent = Mm(12.5 if not nt else 20)
                if nt:
                    fmt.first_line_indent = Mm(-20 if level < 3 else 0)
                if name == HEADINGS[1]:
                    put(style.element.get_or_add_pPr(), "shd", fill=BLUE, val="clear")
                put(style.element.get_or_add_pPr(), "outlineLvl", val=level)
            if name == "Quote":
                fmt.left_indent = fmt.right_indent = Mm(10)
            if toc and name != "TOC Heading":
                fmt.left_indent = Mm(12.5 + (int(name[-1]) - 1) * 7)
                fmt.first_line_indent = Mm(-12.5)
                fmt.tab_stops.add_tab_stop(Mm(168), WD_TAB_ALIGNMENT.RIGHT, WD_TAB_LEADER.DOTS)
                fmt.space_after = Pt(5)
            if name in ("НТ точки", "НТ точки под точками", "List Bullet"):
                num = style.element.get_or_add_pPr().get_or_add_numPr()
                num.get_or_add_ilvl().val = 0
                num.get_or_add_numId().val = numbering(doc, True, nt, name.endswith("точками"))
        font = style.font
        font.name = DISPLAY if display else BODY if nt or (toc and brand) else PRINT
        font.size = Pt(size)
        font.bold = bold
        font.italic = name in ("Quote", "Heading 4")
        font.all_caps = display and not char
        font.color.rgb = RGBColor.from_string(
            "FFFFFF" if name == HEADINGS[1] else BLUE if display else "000000"
        )
        faces = style.element.rPr.rFonts
        for key in ["eastAsia", "cs"]:
            faces.set(qn("w:" + key), font.name)
    table = (
        styles["Table Grid"] if "Table Grid" in styles else styles.add_style("Table Grid", ST.TABLE)
    )
    table.hidden = False
    table.quick_style = True
    if active:
        borders(
            table.element.find(qn("w:tblPr"))
            if table.element.find(qn("w:tblPr")) is not None
            else put(table.element, "tblPr"),
            False,
        )
        put(doc.settings.element, "autoHyphenation", val="0")
    embed(doc)


def borders(props, brand):
    """Задаёт одинаковую толщину всех границ таблицы."""
    br = put(props, "tblBorders")
    for name in ("top", "left", "bottom", "right", "insideH", "insideV"):
        put(br, name, val="single", sz=4, color=BLUE if brand else "000000")


def field(p, instruction, result, parent=None, digits=False):
    """Создаёт сложное обновляемое поле с текущим кэшированным результатом."""

    def run():
        """Вкладывает поля в гиперссылку при сборке содержания."""
        r = p.add_run()
        if parent is not None:
            parent.append(r._r)
        return r

    run()._r.append(xml("fldChar", fldCharType="begin"))
    code = xml("instrText")
    code.set(qn("xml:space"), "preserve")
    code.text = " " + instruction + " "
    run()._r.append(code)
    run()._r.append(xml("fldChar", fldCharType="separate"))
    r = run()
    r.text = str(result)
    if digits:
        r.style = DIGITS
    run()._r.append(xml("fldChar", fldCharType="end"))
    return r


def bookmark(p, key, idx):
    """Ограничивает цель REF содержимым абзаца."""
    start = xml("bookmarkStart", id=idx, name=key)
    p._p.insert(1 if p._p.pPr is not None else 0, start)
    p._p.append(xml("bookmarkEnd", id=idx))


def toc(doc, entries, brand):
    """Создаёт одну область TOC 1–3 с кликабельными ссылками без повторного заголовка."""
    p = doc.add_paragraph("Содержание", "TOC Heading")
    p.paragraph_format.keep_with_next = True
    for i, b in enumerate(entries):
        p = doc.add_paragraph(style="TOC " + str(b["level"]))
        if i == 0:
            p.add_run()._r.append(xml("fldChar", fldCharType="begin"))
            inst = xml("instrText")
            inst.text = r' TOC \o "1-3" \h \z \u '
            p.add_run()._r.append(inst)
            p.add_run()._r.append(xml("fldChar", fldCharType="separate"))
        link = xml("hyperlink", anchor=b["id"], history="1")
        p._p.append(link)
        link.append(p.add_run(b["text"] + "\t")._r)
        field(p, "PAGEREF " + b["id"] + r" \h", b.get("page", 1), link, brand)
    if entries:
        p.add_run()._r.append(xml("fldChar", fldCharType="end"))


def title(doc, v):
    """Форма 12 по набору реквизитов проекта без воспроизведения подписей."""

    def line(s, style="Normal", align=Align.CENTER, sz=12, strong=False):
        """Выравнивает отдельно шапку, блок согласования и наименование."""
        p = doc.add_paragraph(s, style)
        p.alignment = align
        p.paragraph_format.first_line_indent = Mm(0)
        if p.runs:
            p.runs[0].font.size = Pt(sz)
            p.runs[0].bold = strong

    line(v.get("org", ""), "Title", sz=15, strong=True)
    line("Регистрационный номер члена СРО " + v.get("sro", ""))
    line(
        "Для служебного пользования (п. 409 Перечня сведений ВС)\nЭкз. № "
        + (v.get("copy") or "____"),
        align=Align.RIGHT,
        sz=10,
    )
    line(
        "СОГЛАСОВАНО\n"
        + v.get("agreeOrg", "")
        + "\n__________ "
        + v.get("agreed", "")
        + "   "
        + v.get("agreeDate", ""),
        align=Align.RIGHT,
        sz=11,
    )
    if v.get("approval"):
        line("УТВЕРЖДАЮ   __________ " + v["approval"], align=Align.RIGHT)
    line(v.get("object", ""), "Title", sz=17, strong=True)
    line(v.get("stage", ""))
    line(v.get("kind", "").upper(), sz=15, strong=True)
    if v.get("correction"):
        line("Корректировка " + v["correction"])
    line(v.get("section", ""), sz=14, strong=True)
    for k in ("part", "book"):
        if v.get(k):
            line(LABELS[k] + " " + v[k])
    line(v.get("code", ""), sz=14, strong=True)
    line("Том " + v.get("volume", ""), sz=15, strong=True)
    line("ГИП   __________ " + v.get("chief", "") + "    " + v.get("date", ""), align=Align.LEFT)


def page_format(section):
    """Определяет формат по фактической геометрии, независимо от ориентации."""
    w, h = sorted([section.page_width.mm, section.page_height.mm])
    for n, (x, y) in enumerate(
        [(841, 1189), (594, 841), (420, 594), (297, 420), (210, 297), (148, 210)]
    ):
        if abs(x - w) < 3 and abs(y - h) < 3:
            return "А" + str(n)
    return f"{round(w)}×{round(h)} мм"


def stamp_table(footer, section, v, part, first, count, form):
    """Создаёт сетку основной надписи с изменяемыми полями листа."""
    width = min(185, section.page_width.mm - 26)
    table = footer.add_table(6, 7, Mm(width))
    table.autofit = False
    for col, w in zip(table.columns, [23, 26, 13, 16, 70, 17, 20]):
        col.width = Mm(w * width / 185)
        for cell in col.cells:
            cell.width = col.width
    borders(table._tbl.tblPr, False)
    margin = put(table._tbl.tblPr, "tblCellMar")
    for edge in ("top", "bottom", "left", "right"):
        put(margin, edge, w=20, type="dxa")

    def cell(r, c, t, end=None):
        """Вписывает значение без подмены инженерной подписи."""
        box = table.cell(r, c)
        if end is not None:
            box = box.merge(table.cell(r, end))
        box.vertical_alignment = VA.CENTER
        p = box.paragraphs[0]
        p.style = "Реквизиты"
        p.alignment = Align.CENTER
        run = p.add_run(t)
        if c == 3:
            put(run._r.get_or_add_rPr(), "spacing", val=-5)
        if len(t) > 48:
            run.font.size = Pt(7)
        return p

    for i, t in enumerate(["Должность", "Фамилия", "Подп.", "Дата"]):
        cell(0, i, t)
    for r, key in enumerate(SIGNERS, 1):
        cell(r, 0, LABELS[key])
        cell(r, 1, v.get(key, ""))
        cell(r, 2, "")
        cell(r, 3, v.get("date", ""))
    cell(0, 4, part.get("code") or v.get("code", ""), 6)
    obj = re.sub(
        r"\b(?:книга|зона)\s*№?\s*\d+(?:\.\d+)*", "", v.get("object", ""), flags=re.I
    ).strip(" .,—-")
    cell(1, 4, " · ".join(filter(None, [obj, v.get("stage")])), 6)
    cell(2, 4, v.get("building", "") if "общеплощад" not in v.get("section", "").lower() else "", 6)
    cell(3, 4, part["caption"])
    cell(3, 5, "Лист")
    cell(3, 6, "Листов")
    cell(4, 4, "Стадия " + ("Р" if "рабоч" in v.get("kind", "").lower() else "П"))
    p = cell(4, 5, "")
    if count > 1:
        field(p, "PAGE", part.get("start", 1))
    cell(4, 6, str(count) if first else "")
    cell(5, 4, v.get("org", ""))
    cell(5, 5, "Формат " + page_format(section), 6)
    for row in table.rows:
        row.height = Mm(5 if form == 3 else 4)
        row.height_rule = WD_ROW_HEIGHT_RULE.AT_LEAST
    tbl = table._tbl
    footer._element.insert(0, tbl)
    p = footer.paragraphs[-1]
    p.style = "Реквизиты"
    p.paragraph_format.line_spacing = Pt(1)


def decorate(
    section, part, v, gost, brand, first_text, count, first_stamp, audit=None, first_section=True
):
    """Отключает наследование шапок на границах форм, меняет поля только активных слоёв."""
    role = part["role"]
    if not gost and not brand:
        return
    if section.page_width is None or section.page_height is None:
        section.page_width, section.page_height = Mm(210), Mm(297)
    is_text = role in ("text", "offer")
    brand_header = brand and (is_text or not gost and role not in ("drawing",))
    stamped = gost and role != "title" and not part.get("stamp")
    section.different_first_page_header_footer = True
    section.left_margin = Mm(20)
    section.right_margin = Mm(7 if gost else 18)
    section.top_margin = Mm(42 if brand_header and first_text else 23 if brand_header else 12)
    section.bottom_margin = Mm(49 if stamped else 18)
    section.header_distance = Mm(5)
    section.footer_distance = Mm(6)
    pilot = stamped and audit and audit.req.get("standard") == "2026"
    if pilot:
        section.right_margin = Mm(5)
        section.bottom_margin = Mm(63 if role == "drawing" or part.get("standalone") else 48)
        section.footer_distance = Mm(2)
        section.top_margin = Mm(44 if brand_header and first_text else 25 if brand_header else 10)
    pr = section._sectPr
    for node in pr.xpath("./w:pgNumType|./w:pgBorders|./w:headerReference|./w:footerReference"):
        pr.remove(node)
    if stamped and not pilot:
        frame = xml("pgBorders", offsetFrom="page")
        for edge in ["top", "left", "bottom", "right"]:
            put(frame, edge, val="single", sz=6, space=31 if edge == "left" else 14, color="000000")
        pr.insert_element_before(frame, "w:cols", "w:docGrid") if hasattr(
            pr, "insert_element_before"
        ) else pr.append(frame)
    for first, head, foot in [
        (True, section.first_page_header, section.first_page_footer),
        (False, section.header, section.footer),
    ]:
        head.is_linked_to_previous = foot.is_linked_to_previous = False
        for p in (head.paragraphs[0], foot.paragraphs[0]):
            p.style = "Реквизиты"
        if brand_header:
            p = head.paragraphs[0]
            key = "first" if first and first_text else "regular"
            w = section.page_width.mm - section.left_margin.mm - section.right_margin.mm
            p.add_run().add_picture(
                str(ASSETS / PROFILE["headers"][key]),
                width=Mm(w),
                height=Mm(32 if key == "first" else 13),
            )
            if PROFILE["addresses"] and key == "first":
                head.add_paragraph(" · ".join(PROFILE["addresses"]), "Реквизиты")
        if pilot:
            from infrastructure.studio_forms import apply_form

            apply_form(section, part, v, first, head, foot, audit, first_section)
        elif stamped:
            stamp_table(
                foot,
                section,
                v,
                part,
                first and first_stamp,
                count,
                3 if role in ("drawing", "spec", "register") or first else 6,
            )
        elif brand_header and not (first and first_text):
            p = foot.paragraphs[0]
            p.style = NT
            p.alignment = Align.RIGHT
            field(p, "PAGE", part.get("start", 1))
