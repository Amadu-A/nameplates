"""Сборка комплекта, повторная вёрстка, измерения, навигация и выдача."""

import html
import io
import re
import subprocess
from collections import Counter
from copy import deepcopy
from pathlib import Path

import pymupdf as pdf
from docx import Document
from docx.enum.section import WD_ORIENT, WD_SECTION
from docx.oxml.ns import qn
from docx.shared import Mm, Pt
from docxcompose.composer import Composer

from application.documentation import validate_request
from domain.documentation import LABELS, ROLES, DocumentError
from infrastructure.import_jobs import read, write
from infrastructure.studio_forms import composition, page_numbers, parts_map, refresh, volume_table
from infrastructure.studio_geometry import PT, read_stamp
from infrastructure.studio_inputs import MAX_PAGES, PILOT, PROFILE, office, text_page
from infrastructure.studio_rules import BLOCK, NOTICE, Audit, process_paragraphs, process_tables
from infrastructure.studio_verify import check_registers, verify_body, verify_objects
from infrastructure.studio_word import (
    bookmark,
    decorate,
    field,
    gallery,
    page_format,
    title,
    toc,
    xml,
)


def input_doc(folder, unit, work):
    """Копирует неизменные исходники из изолированной области задания."""
    root = folder / unit["id"].split("_")[0]
    src = root / (f"unit-{unit['restored']}.docx" if "restored" in unit else "input.docx")
    if not unit["page"] and unit["role"] != "drawing":
        return Document(src)
    if not unit["page"]:
        path = office(src, work).rename(work / (unit["id"] + ".pdf"))
    else:
        path = root / {".pdf": "original.pdf", ".doc": "input.pdf", ".docx": "input.pdf"}.get(
            unit["format"], "cad.pdf"
        )
    doc = Document()
    with pdf.open(path) as original:
        if not unit["page"] and len(original) != 1:
            raise DocumentError("Для многостраничной ГЧ Word загрузите печатный PDF.")
        page = original[(unit["page"] or 1) - 1]
        w, h = page.rect.width * 25.4 / 72, page.rect.height * 25.4 / 72
        if w < 100 or h < 100 or max(w, h) > 558:
            raise DocumentError(
                "Размер листа выходит за границы формата Word. Приложите PDF в масштабе до А3."
            )
        sec = doc.sections[0]
        sec.orientation = WD_ORIENT.LANDSCAPE if w > h else WD_ORIENT.PORTRAIT
        sec.page_width, sec.page_height = Mm(w), Mm(h)
        if unit["role"] == "drawing":
            image = page.get_pixmap(matrix=pdf.Matrix(2, 2))
            p = doc.add_paragraph()
            p.paragraph_format.first_line_indent = Mm(0)
            p.paragraph_format.space_before = p.paragraph_format.space_after = Pt(0)
            p.paragraph_format.line_spacing = 1.0
            shape = p.add_run().add_picture(io.BytesIO(image.tobytes("png")), width=Mm(w))
            unit["vector"] = (path, page.number)
            unit["shape"] = shape
        else:
            clips = []
            text_page(page, doc, unit["notes"], clips)
            if clips and not page.rotation:
                unit["clips"] = (path, page.number, clips)
    return doc


def clean(doc, audit, unit):
    """Удаляет только сгенерированный пролог и подтверждённое поле старого содержания."""
    body = doc.element.body
    existing = body.xpath(".//w:bookmarkStart[@w:name='StudioBody']")
    if existing and audit.req["gost"]:
        target = existing[0]
        while target.getparent() is not body:
            target = target.getparent()
        for node in list(body):
            if node is target:
                break
            body.remove(node)
    ids = set()
    for node in body.xpath(".//w:bookmarkStart"):
        name = node.get(qn("w:name"), "")
        if name.startswith(("NTU", "StudioBody", "NTREG")):
            ids.add(node.get(qn("w:id")))
            node.getparent().remove(node)
    for node in body.xpath(".//w:bookmarkEnd"):
        if node.get(qn("w:id")) in ids:
            node.getparent().remove(node)
    if not audit.req["gost"]:
        return
    level = 0
    for node in list(body):
        if node.tag == qn("w:sectPr"):
            continue
        txt = "".join(node.xpath(".//w:t/text()")).strip().lower()
        field = "".join(node.xpath(".//w:instrText/text()"))
        style = node.xpath("./w:pPr/w:pStyle/@w:val")
        is_toc = bool(re.search(r"\bTOC\b", field, re.I))
        if (
            is_toc
            or level
            or txt in ("оглавление", "содержание")
            or (style and re.match("toc[1-9]", style[0], re.I))
        ):
            if is_toc or level:
                level = max(
                    0,
                    level
                    + len(node.xpath(".//w:fldChar[@w:fldCharType='begin']"))
                    - len(node.xpath(".//w:fldChar[@w:fldCharType='end']")),
                )
            body.remove(node)
            audit.add("ОГЛ-01", "Исходное содержание", after="Пересобрано по уровням")
    if level:
        raise DocumentError(
            "Незакрытое поле содержания в Word. Исправьте его или загрузите копию без оглавления."
        )
    if body.xpath(".//w:instrText[contains(.,'TOC ')]"):
        audit.issue("ОГЛ-01", unit["name"], "Несколько несогласованных полей содержания.", True)


class SectionComposer(Composer):
    """Сохраняет соответствие пар идентификаторов в том числе при вложенных REF."""

    def renumber_bookmarks(self):
        """Связывает каждый конец с началом его собственной закладки."""
        from collections import defaultdict

        pending = defaultdict(list)
        count = 0
        for elem in self.doc.element.body.xpath(".//w:bookmarkStart|.//w:bookmarkEnd"):
            old = elem.get(qn("w:id"))
            if elem.tag == qn("w:bookmarkStart"):
                count += 1
                pending[old].append(str(count))
                elem.set(qn("w:id"), str(count))
            elif pending[old]:
                elem.set(qn("w:id"), pending[old].pop())


def append(master, source):
    """Явно переносит последнюю секцию, которую docxcompose обычно пропускает."""
    section = master.add_section(WD_SECTION.NEW_PAGE)
    props = deepcopy(source.sections[-1]._sectPr)
    for ref in props.xpath("./w:headerReference|./w:footerReference"):
        props.remove(ref)
    section._sectPr.getparent().replace(section._sectPr, props)
    SectionComposer(master).append(source, remove_property_fields=False)
    master.sections[-1].start_type = WD_SECTION.NEW_PAGE


def register(drawings, audit):
    """Сводит самостоятельные обозначения с исходными номерами листов."""
    doc = Document()
    doc.sections[0].page_width, doc.sections[0].page_height = Mm(210), Mm(297)
    gallery(doc, False)
    table = doc.add_table(rows=1, cols=3, style="Table Grid")
    table.rows[0].cells[0].text = "Обозначение"
    table.rows[0].cells[1].text = "Листы графической части"
    table.rows[0].cells[2].text = "Примечание"
    counts = Counter(p["code"] or audit.v.get("code", "") for p in drawings)
    for code, total in counts.items():
        row = table.add_row().cells
        row[0].text = code
        row[2].text = f"{total} л."
        p = row[1].paragraphs[0]
        for j, drawing in enumerate(drawings):
            if (drawing["code"] or audit.v.get("code", "")) != code:
                continue
            if p.text:
                p.add_run(", ")
            number = drawing["sheet"]
            if not number:
                p.add_run("—")
                continue
            key = f"NTREG{j}"
            p._p.append(xml("bookmarkStart", name=key, id=60000 + j))
            p.add_run(number)
            p._p.append(xml("bookmarkEnd", id=60000 + j))
            ref = ("лис", number)
            audit.refs[ref] = None if ref in audit.refs else key
    row = table.add_row().cells
    row[0].text = "Всего"
    row[2].text = str(len(drawings)) + " л."
    for i, val in enumerate(
        ["Первый лист ГЧ", ", ".join(counts), str(dict(counts)), str(len(drawings))], 1
    ):
        audit.add(f"ВЕД-{i:02d}", "Ведомость", after=val)
    return doc


def volume_toc(doc, docs, brand):
    """Отдельный перечень тома с PAGEREF вне обновляемого поля содержания ТЧ."""
    if not any(u["role"] in ("register", "drawing", "spec") for u, _ in docs):
        return []
    doc.add_paragraph("Содержание тома", "TOC Heading")
    entries = []
    previous = None
    for i, (u, _) in enumerate(docs):
        role = u["role"]
        if role == "title" or (role == "text" and previous == "text"):
            continue
        previous = role
        label = {"text": "Текстовая часть", "offer": "Служебный документ"}.get(role, u["caption"])
        if role == "drawing":
            label = " · ".join(
                filter(None, [u.get("code"), "Лист " + u["sheet"] if u.get("sheet") else "", label])
            )
        label = f"{len(entries) + 1}. {label}"
        key = f"NTUnit{i + 1}"
        p = doc.add_paragraph(style="TOC 1")
        link = xml("hyperlink", anchor=key, history="1")
        p._p.append(link)
        link.append(p.add_run(label + "\t")._r)
        field(p, "PAGEREF " + key + r" \h", 1, link, brand)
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


def assemble(folder, work, parts, audit):
    """Строит единый редактируемый документ по карте выбранных листов."""
    req = audit.req
    gost, brand = req["gost"], req["brand"]
    pilot = gost and req.get("standard") == "2026"
    docs = []
    if pilot and req.get("volumes", "").strip():
        docs.append(composition(req))
        audit.add("ПД-13", "Состав ПД", after=docs[0][0]["code"])
    drawings = [u for u in parts if u["role"] == "drawing"]
    need_list = gost and drawings and not any(u["role"] == "register" for u in parts)
    for part in parts:
        audit.unit = part
        audit.current = ""
        role = part["role"]
        if need_list and role == "drawing":
            item = dict(
                id="reg",
                role="register",
                caption="Ведомость графической части",
                name="Ведомость",
                code="",
                sheet="",
                page=None,
            )
            docs.append((item, register(drawings, audit)))
            need_list = False
        source = input_doc(folder, part, work)
        if role == "title" and gost:
            if (
                source.tables
                or source.inline_shapes
                or len(source.paragraphs) > 50
                or any(
                    p.text and (len(p.text) > 200 or p.style.name.startswith("Heading"))
                    for p in source.paragraphs
                )
                or source.element.body.xpath(
                    ".//w:br[@w:type='page']|.//m:oMath|.//w:pict|.//w:drawing"
                )
            ):
                audit.issue(
                    "ТИТ-07",
                    "Исходный титул",
                    "Титул пересобран. Проверьте неперенесённые элементы исходного шаблона.",
                    True,
                )
            audit.add("ТИТ-01", "Исходный титул", after="Заменён единой формой по реквизитам")
            continue
        if role == "drawing" and part.get("stamp") and not gost:
            audit.add("ГЧ-03", part["name"], after="Существующий штамп сохранён")
        if role != "drawing":
            part["stamp"] = False
        if role != "drawing":
            clean(source, audit, part)
            style_brand = brand and (not gost or role in ("text", "offer"))
            gallery(source, style_brand, gost or brand)
            before = len(audit.blocks)
            process_paragraphs(source, audit, style_brand, gost)
            if (
                role in ("text", "offer")
                and (not part.get("page") or part["page"] == 1)
                and not any(b["level"] for b in audit.blocks[before:])
                and gost
            ):
                first = next((p for p in source.paragraphs if p.text.strip()), None)
                if first is not None and len(first.text) < 130 and len(audit.blocks) > before:
                    audit.blocks[before]["level"] = 1
                    first.style = "НТ Заголовок" if style_brand else "Heading 1"
                    audit.add("ОГЛ-02", "Начало ТЧ", after="Заголовок из первой строки")
            if (
                gost
                and role in ("text", "offer")
                and not any(b["level"] for b in audit.blocks)
                and (source.tables or source.paragraphs)
            ):
                name = audit.v.get("section") or "Текстовая часть"
                header = source.add_paragraph(name, "НТ Заголовок" if style_brand else "Heading 1")
                source.element.body.insert(0, header._p)
                audit.record(header, "NTS" + part["id"], "Раздел", 1)
                audit.blocks.insert(before, audit.blocks.pop())
                audit.add("ОГЛ-02", part["name"], after=name)
            prev = audit.specs
            process_tables(source, audit, style_brand, gost)
            if gost and role == "spec" and audit.specs == prev:
                audit.issue("СПЕЦ-01", part["name"], "Нужна редактируемая таблица формы 1.", True)
        part["entered_caption"] = part.get("caption", "")
        part["caption"] = {
            "register": "Ведомость графической части",
            "spec": "Спецификация оборудования, изделий и материалов",
            "drawing": part.get("caption") or Path(part["name"]).stem,
        }.get(role, audit.v.get("section") or ROLES[role])
        if pilot and role in ("text", "offer", "spec"):
            part["caption"] = part["entered_caption"] or part["caption"]
        if role == "drawing" and gost and not part["stamp"]:
            if re.match("экспликация", part["caption"], re.I):
                part["caption"] = ""
                audit.issue(
                    "ОСН-15", part["name"], "Уточните наименование изображения в графе 4.", True
                )
            elif not part.get("entered_caption"):
                audit.issue(
                    "ОСН-11",
                    part["name"],
                    "Наименование изображения предложено по имени файла. Проверьте графу 4.",
                )
        docs.append((part, source))
    audit.finish()
    entries = [b for b in audit.blocks if 1 <= b["level"] <= 3]
    no_title = (
        pilot
        and len(docs) == 1
        and docs[0][0].get("standalone")
        and docs[0][0]["role"] in ("text", "spec", "register")
    )
    if gost and not no_title:
        main = Document()
        main.sections[0].page_width, main.sections[0].page_height = Mm(210), Mm(297)
        gallery(main, brand)
        title(main, audit.v)
        if pilot and audit.v.get("date"):
            from datetime import datetime

            main.add_paragraph(
                str(datetime.strptime(audit.v["date"], "%d.%m.%y").year)
            ).alignment = 1
        prefix = dict(id="title", name="Титул", role="title", caption="Титульный лист")
        docs.insert(0, (prefix, main))
        parts_map(docs)
        if (
            entries
            or (pilot and len(docs) > 2)
            or any(u["role"] in ("register", "drawing", "spec") for u, _ in docs)
        ):
            contents = Document()
            contents.sections[0].page_width, contents.sections[0].page_height = Mm(210), Mm(297)
            gallery(contents, brand)
            volume = (
                volume_table(contents, docs, audit.v)
                if pilot
                else volume_toc(contents, docs, brand)
            )
            if volume and pilot:
                audit.add("ТОМ-02", "Содержание тома", after=str(len(volume)) + " документов")
                if entries:
                    contents.add_page_break()
            if entries:
                toc(contents, entries, brand)
            if volume:
                entries = volume + entries
                audit.blocks.extend(volume)
            if volume or entries:
                caption = (
                    "Содержание тома " + audit.v.get("volume", "")
                    if pilot and volume
                    else "Содержание"
                )
                docs.insert(
                    1,
                    (
                        dict(
                            id="toc",
                            name=caption,
                            role="toc",
                            caption=caption,
                            code=audit.v.get("code", "") + "-С" if pilot and volume else "",
                        ),
                        contents,
                    ),
                )
    elif not docs:
        raise DocumentError("Нет материала для оформления.")
    elif no_title and entries:
        audit.issue(
            "ОГЛ-01",
            "Самостоятельный выпуск",
            "Выбран выпуск без титула и общего оглавления. Для тома уберите отметку самостоятельного документа.",
        )
    parts_map(docs)
    main = docs[0][1]
    sections = []
    body = False
    for i, (part, source) in enumerate(docs):
        if part["role"] == "drawing":
            shape = part.pop("shape")
            sec = source.sections[0]
            pad = 1 if part["stamp"] or not gost else 28
            ratio = min(
                (sec.page_width.mm - pad) / sec.page_width.mm,
                (sec.page_height.mm - (3 if pad == 1 else 67)) / sec.page_height.mm,
            )
            part["notes"].append(
                f"Выход {sec.page_width.mm:.1f}×{sec.page_height.mm:.1f} мм, в Word {ratio * 100:.2f} %, PDF "
                + ("1:1" if pad == 1 else f"{ratio * 100:.2f} %")
            )
            if ratio < 0.99:
                audit.unit = part
                audit.issue(
                    "ГЧ-02",
                    part["name"],
                    f"Лист вписан в доступное поле, масштаб {ratio * 100:.1f} %. Проверьте печать.",
                )
            shape.width, shape.height = (
                Mm(sec.page_width.mm * ratio),
                Mm(sec.page_height.mm * ratio),
            )
            gallery(source, False)
        p = next(iter(source.paragraphs), None)
        if p is None or source.element.body[0].tag != qn("w:p"):
            p = source.add_paragraph()
            source.element.body.insert(0, p._p)
            p.paragraph_format.line_spacing = Pt(1)
            p.paragraph_format.space_after = Pt(0)
        if not body and part["id"] not in ("title", "toc", "reg", "composition"):
            bookmark(p, "StudioBody", 70001)
            body = True
        bookmark(p, "NTUnit" + str(i), 80000 + i)
        sections.extend([part] * len(source.sections))
        if i:
            append(main, source)
    if len(sections) != len(main.sections):
        raise DocumentError("Не удалось согласовать разделы Word. Проверьте разрывы разделов.")
    for node in main.element.body.xpath(".//w:bookmarkStart[@w:name='StudioBody']"):
        if not body:
            node.getparent().remove(node)
    return main, sections, entries


def section_styles(doc, sections, audit, count):
    """Отрисовывает колонтитулы один раз, оставляя поля доступными для обновления."""
    first_text = first_stamp = True
    seen = set()
    for section, part in zip(doc.sections, sections):
        role = part["role"]
        audit.unit = part
        if role == "drawing" and (part["stamp"] or not audit.req["gost"]):
            section.left_margin = section.right_margin = section.top_margin = (
                section.bottom_margin
            ) = Mm(0.2)
            section.header_distance = section.footer_distance = Mm(0)
            for ref in section._sectPr.xpath("./w:headerReference|./w:footerReference"):
                section._sectPr.remove(ref)
            for hf in [
                section.header,
                section.footer,
                section.first_page_header,
                section.first_page_footer,
            ]:
                hf.is_linked_to_previous = False
                hf.paragraphs[0].paragraph_format.line_spacing = Pt(1)
            if part["stamp"]:
                audit.issue(
                    "ОСН-07",
                    part["name"],
                    "Низ справа. Штамп сохранён. Сверьте в САПР. "
                    + ", ".join(
                        f"{label} {part.get(a)} → {part.get(b)}"
                        for a, b, label in [
                            ("source_code", "code", "Обозначение"),
                            ("source_sheet", "sheet", "Лист"),
                        ]
                        if part.get(a) and part[a] != part.get(b)
                    ),
                    bool(
                        part.get("source_code")
                        and part["source_code"] != part["code"]
                        or part.get("source_sheet")
                        and part["source_sheet"] != part["sheet"]
                    ),
                )
            continue
        decorate(
            section,
            part,
            audit.v,
            audit.req["gost"],
            audit.req["brand"],
            first_text,
            count,
            first_stamp,
            audit,
            part["id"] not in seen,
        )
        seen.add(part["id"])
        if role in ("text", "offer"):
            first_text = False
        if role != "title" and audit.req["gost"]:
            values = [
                audit.v.get("date", ""),
                "Н. контр. / ГИП",
                "Разработал → Проверил → Рук. гр. → Н. контр. → ГИП",
                audit.v.get("object", ""),
                page_format(section),
                "Форма 3" if role == "text" else None,
                "Форма 3" if role in ("spec", "drawing") else None,
                "Только первый лист" if first_stamp else "Пусто",
                "Поле PAGE" if count > 1 else "Пусто",
                "Здание" if audit.v.get("building") else "Пусто",
                part["caption"],
                "Н. контр.",
                part.get("code") or audit.v.get("code", ""),
                "В надписи" if role == "register" else None,
                "Без экспликации",
                "Рамка",
            ]
            if part.get("form"):
                values[5:9] = [
                    f"Форма {part['form']} по СПДС 5.2" if role != "drawing" else None,
                    f"Форма {part['form']}" if role == "drawing" else None,
                    "По первому листу документа",
                    "По графе 7 документа",
                ]
            for i, val in enumerate(values, 1):
                if val is not None:
                    audit.add(f"ОСН-{i:02d}", part["name"], after=val)
            first_stamp = False
    audit.unit = {}


def anchors(result, blocks):
    """Читает экспортированные назначения и сверяет их с видимым текстом."""
    names = result.resolve_names()
    pages = [page.get_text() for page in result]
    # Writer кодирует подчёркивание имени как 5F. При потере закладки нельзя
    # подменять заголовок его же вхождением в содержании или на титуле.
    last = max(0, names.get("StudioBody", {}).get("page", 0))
    for b in blocks:
        dest = names.get(b["id"]) or names.get(b["id"].replace("_", "5F"), {})
        pos = dest.get("page", -1)
        if pos < 0:
            needle = " ".join(b["text"].lower().split())[:45]
            pos = next(
                (
                    j
                    for j in range(last, len(result))
                    if needle in " ".join(pages[j].lower().split())
                ),
                last,
            )
        last = max(0, min(pos, len(result) - 1))
        b["page"] = last + 1
    return names, pages


def update(doc, entries, count):
    """Синхронизирует кэш PAGEREF и количество листов в первой надписи."""
    cache = {b["id"]: b.get("sheet", b["page"]) for b in entries}
    for node in doc.element.body.xpath(".//w:instrText"):
        m = re.match(r"\s*PAGEREF\s+(\w+)", node.text or "")
        if m and m[1] in cache:
            after = node.getparent().getnext()
            if after is not None and after.getnext() is not None:
                runs = after.getnext().xpath("./w:t")
                if runs:
                    runs[0].text = str(cache[m[1]])
    for sec in doc.sections:
        if sec.first_page_footer.is_linked_to_previous:
            continue
        for table in sec.first_page_footer.tables:
            if (
                len(table.rows) == 6
                and len(table.columns) == 7
                and table.cell(3, 6).text == "Листов"
                and table.cell(4, 6).text
            ):
                table.cell(4, 6).paragraphs[0].runs[0].text = str(count)


def locate(page, text):
    """Координаты отмечаются только у текста, реально найденного на странице."""
    phrase = " ".join(text.split())
    if not phrase:
        return []
    for token in dict.fromkeys([phrase[:160], phrase[:52], phrase[:26], phrase.upper()[:52]]):
        loc = page.search_for(token)
        if loc:
            return [round(x, 2) for x in loc[0]]
    return []


def compact(value):
    """Проверка отображения независимо от разрывов строк и верхнего регистра."""
    return re.sub(r"\s+", "", value.casefold())


def verify_mark(mark, expected, audit, physical):
    """Факт читается только из соответствующей графы, независимо от номера PDF."""
    if mark["count"] > 1 or not mark["found"] or mark["number"] != expected:
        detail = (
            "обнаружен второй штамп"
            if mark["count"] > 1
            else f"расчёт {expected or 'пусто'}, прочитано {mark['number'] or 'не удалось проверить'}"
        )
        audit.issue("ВЕД-05", f"Страница {physical}", "Сверьте графу 7. " + detail, True)


def verify_pdf(result, doc, sections, entries, audit, names, pages):
    """Измеряет геометрию, проверяет надписи и формирует переходы на страницы текущей версии."""
    req = audit.req
    starts = []
    seen = set()
    for p in sections:
        if p["id"] not in seen:
            seen.add(p["id"])
            start = names.get("NTUnit" + str(len(starts)), {}).get("page", -1)
            if start < 0:
                start = next(
                    (b["page"] - 1 for b in audit.blocks if b["unit"] == p["id"]), len(starts)
                )
            starts.append((start, p))
    starts.sort(key=lambda t: t[0])
    summary = []
    links = []
    targets = {b["id"]: b["page"] for b in entries}
    toc_start = next((n for n, p in starts if p["role"] == "toc"), -1)
    toc_end = next((n for n, p in starts if n > toc_start), len(result))
    if not entries or not req["gost"]:
        toc_end = toc_start
    for b in entries:
        if b["page"] <= len(result) and not b.get("volume"):
            links.append([1, b["text"], b["page"]])
    for n, p in starts:
        if p["role"] not in ("text", "offer") and 0 <= n < len(result):
            links.append([1, p["caption"], n + 1])
    links.sort(key=lambda x: x[2])
    if links:
        result.set_toc(links)
    for n in range(max(toc_start, 0), toc_end):
        page = result[n]
        for old in page.get_links():
            page.delete_link(old)
        used_boxes = set()
        for b in entries:
            if b["id"] not in targets or b["page"] <= toc_end:
                continue
            box = locate(page, b["text"])
            if b.get("volume"):
                hits = page.search_for(b["text"] + " · стр.") or page.search_for(b["text"])
                box = next((list(r) for r in hits if round(r.y0) not in used_boxes), [])
                if box:
                    used_boxes.add(round(box[1]))
            if not box:
                continue
            zone = pdf.Rect(box)
            zone.x1 = page.rect.width - 28
            page.insert_link(
                dict(
                    kind=pdf.LINK_GOTO,
                    page=b["page"] - 1,
                    to=pdf.Point(0, 0),
                    **{"from": zone},
                )
            )
            targets.pop(b["id"], None)
    if targets and toc_start >= 0:
        audit.issue(
            "ОГЛ-03",
            "Содержание",
            "Проверьте ссылки и заголовки: "
            + ", ".join(b["text"][:60] for b in entries if b["id"] in targets),
            True,
        )
    bypage = {}
    for b in audit.blocks:
        bypage.setdefault(b["page"], []).append(b)
    pdf_fonts = set()
    for i, page in enumerate(result):
        start, part = next(((s, u) for s, u in reversed(starts) if s <= i), starts[0])
        audit.unit = part
        physical = i + 1
        role = part["role"]
        content = pages[i]
        page_blocks = bypage.get(physical, [])
        editable = []
        for b in page_blocks:
            if not b["editable"]:
                continue
            rect = locate(page, b["text"]) if len(page_blocks) < 100 else []
            editable.append(dict(key=b["id"], label=b["place"], value=b["text"], box=rect))
        if role != "drawing":
            for key, val in audit.v.items():
                if val and (box := locate(page, val)):
                    editable.insert(0, dict(key=key, label=LABELS[key], value=val, box=box))
        if role == "toc":
            for b in entries:
                if b["editable"] and (box := locate(page, b["text"])):
                    editable.append(dict(key=b["id"], label="Заголовок", value=b["text"], box=box))
        fmt = None
        expected_sheet = "—"
        mark = {}
        stamped = req["gost"] and role != "title" and not part.get("stamp")
        if stamped:
            expected = part.get("code") or audit.v.get("code")
            stamp_text = page.get_text(
                clip=pdf.Rect(
                    page.rect.width - 190 * PT,
                    page.rect.height - 63 * PT,
                    page.rect.width,
                    page.rect.height,
                )
            )
            if expected and compact(expected) not in compact(stamp_text):
                audit.issue(
                    "ОСН-13",
                    f"Страница {physical}",
                    "Не найдено обозначение документа в штампе.",
                    True,
                )
            fmt = re.findall(r"Формат\s+(\S+)", content)
            if (
                len(fmt) != 1
                or not part.get("form")
                and ("ГИП" not in content or "Листов" not in content)
            ):
                audit.issue(
                    "ОСН-05",
                    f"Страница {physical}",
                    "Сверьте количество и видимость основных надписей.",
                    True,
                )
            mark = read_stamp(page)
            expected_sheet = physical
            if part.get("form"):
                expected_sheet = (
                    None
                    if part.get("count") == 1
                    else int(part["sheet"])
                    if role == "drawing" and part.get("sheet", "").isdigit()
                    else physical - part.get("offset", 0)
                )
            verify_mark(mark, expected_sheet, audit, physical)
            if (
                part.get("form")
                and physical == part.get("start")
                and part["first"]
                and mark["total"] != part["count"]
            ):
                audit.issue(
                    "ОСН-08",
                    f"Страница {physical}",
                    f"Листов в надписи {mark['total'] or 'не прочитано'}, расчёт {part['count']}.",
                    True,
                )
        if role not in ("title", "toc", "composition", "register", "drawing"):
            form = part.get("form") if start == i else 6 if part.get("form") else None
            verify_body(page, part, page_blocks, audit, form)
        if role != "drawing" and part.get("clips"):
            path, idx, clips = part["clips"]
            images = page.get_image_info()
            for dimensions, box in list(clips):
                hit = next((m for m in images if (m["width"], m["height"]) == dimensions), None)
                if hit:
                    with pdf.open(path) as source:
                        area = pdf.Rect(hit["bbox"])
                        page.draw_rect(area, color=None, fill=(1, 1, 1), overlay=True)
                        page.show_pdf_page(area, source, idx, clip=pdf.Rect(box))
                    clips.remove((dimensions, box))
                    images.remove(hit)
        if role == "drawing" and part.get("vector"):
            path, idx = part["vector"]
            with pdf.open(path) as orig:
                images = page.get_image_info(xrefs=True)
                if len(images) == 1 and images[0]["xref"]:
                    if orig[idx].rotation:
                        orig[idx].remove_rotation()
                    bbox = pdf.Rect(images[0]["bbox"])
                    # Одинаковые рисунки могут иметь общий xref на разных страницах.
                    page.draw_rect(bbox, color=None, fill=(1, 1, 1), overlay=True)
                    page.show_pdf_page(
                        bbox if stamped else page.rect, orig, idx, keep_proportion=True
                    )
                    if part.get("stamp"):
                        mark = read_stamp(page)
                        if part.get("sheet", "").isdigit() and req["gost"]:
                            expected_sheet = int(part["sheet"])
                            verify_mark(mark, expected_sheet, audit, physical)
                else:
                    audit.issue(
                        "ГЧ-02",
                        part["name"],
                        "Сохранено растровое представление. Проверьте масштаб.",
                    )
        if role == "title" and req["gost"]:
            for key in ("object", "volume", "code", "stage", "kind"):
                if audit.v.get(key) and compact(audit.v[key]) not in compact(content):
                    audit.issue(
                        "ТИТ-07", f"Титул · {LABELS[key]}", "Значение не найдено в PDF.", True
                    )
        if stamped and fmt:
            for sec, unit in zip(doc.sections, sections):
                if (
                    unit is part
                    and abs(sec.page_width.pt - page.rect.width) < 3
                    and abs(sec.page_height.pt - page.rect.height) < 3
                    and page_format(sec).split()[0] in fmt
                ):
                    break
            else:
                audit.issue(
                    "ОСН-05",
                    f"Страница {physical}",
                    "Размер и обозначение формата не совпадают.",
                    True,
                )
        fonts = [f[3].split("+")[-1] for f in page.get_fonts()]
        pdf_fonts.update(fonts)
        summary.append(
            dict(
                page=physical,
                source=part["name"],
                unit=part["id"],
                role=role,
                original=part.get("page"),
                sheet=part.get("source_sheet", ""),
                sheetNow=part.get("sheet", ""),
                code=part.get("code") or audit.v.get("code", ""),
                caption=part["caption"],
                width=page.rect.width,
                height=page.rect.height,
                stamp=mark.get("number")
                or (
                    "пусто"
                    if mark.get("found") and expected_sheet is None
                    else "не удалось проверить"
                    if stamped or part.get("stamp")
                    else "—"
                ),
                expected=expected_sheet if expected_sheet is not None else "пусто",
                stampBox=mark.get("box", []),
                registered="—",
                toc=[b["text"] for b in entries if b["page"] == physical],
                blocks=editable,
            )
        )
    audit.unit = {}
    for unit in {p["id"]: p for p in sections}.values():
        if unit.get("clips") and unit["clips"][2]:
            audit.issue(
                "СВЕРКА-01",
                unit["name"],
                "Нужна сверка растровой копии рисунка. Для точного переноса выберите графический лист.",
                True,
            )
    # Проверяем видимый текст на соседних страницах, независимо от меток OOXML.
    plain = [compact(v).replace("\u00ad", "") for v in pages]
    for b in audit.blocks:
        if not b["editable"] or len(b["text"]) < 5:
            continue
        start = b["page"] - 1
        sample = compact(b["text"]).replace("\u00ad", "")
        if (
            sample
            and sample not in plain[start]
            and sample not in "".join(plain[max(0, start - 1) : start + 3])
        ):
            visible = "\n".join(pages[max(0, start - 1) : start + 3])
            if sample in compact(re.sub(r"(?<=[а-яА-ЯёЁ])-\s*\n(?=[а-яё])", "", visible)):
                audit.add(
                    "ТАБ-10" if b["place"].startswith("Таблица") else "ТЕК-10",
                    b["place"],
                    reason="Проверьте перенос слова в PDF.",
                    level=NOTICE,
                    block=b["id"],
                )
                continue
            audit.add(
                "СВЕРКА-01",
                b["place"],
                b["text"][:150],
                "",
                "Не удалось подтвердить текст DOCX в PDF. Проверьте переносы и шрифты.",
                BLOCK,
                b["id"],
            )
    if req["gost"] and not any("bold" in name.lower() for name in pdf_fonts):
        audit.issue("ШРИФТ-01", "PDF", "Не найдено фактическое полужирное начертание.", True)
    if (
        req["brand"]
        and any(
            b["level"]
            and b["level"] < 4
            and b["unit"] in {p["id"] for p in sections if p["role"] in ("text", "offer")}
            for b in entries
        )
        and not any("tektur" in name.lower() for name in pdf_fonts)
    ):
        audit.issue("ШРИФТ-02", "PDF", "Отсутствует начертание Tektur Tight.", True)
    blockmap = {b["id"]: b for b in audit.blocks}
    sources = {
        p["id"]: p["name"] + (f" · стр. {p['page']}" if p.get("page") else "") for p in sections
    }
    for item in audit.items:
        block = blockmap.get(item.get("block"))
        if block and item["code"].startswith("РУЧН-"):
            item["place"] = block["place"]
        if item.get("unit"):
            item["place"] = sources.get(item["unit"], "") + " · " + item["place"]
        page = next((s["page"] for s in summary if s["unit"] == item.get("unit")), 1)
        item["page"] = block["page"] if block else page
    audit.objects = verify_objects(doc, result, summary, audit)
    check_registers(result, summary, sections, audit)
    return summary, sorted(pdf_fonts)


def protocol(out, data):
    """Самодостаточный отчёт без скриптов, внешних ресурсов и открытой разметки ввода."""

    def esc(s):
        """Экранирует сведения владельца."""
        return html.escape(str(s))

    def row(values):
        """Собирает строку отчёта."""
        return "<tr>" + "".join("<td>" + esc(x) + "</td>" for x in values) + "</tr>"

    result = [
        '<!DOCTYPE html><html lang="ru"><meta charset="utf-8"><title>Протокол оформления</title><style>body{font:14px Tahoma,sans-serif;color:#24374a;margin:3%}h1,h2{color:#3672A5}table{width:100%;border-collapse:collapse}td{border:1px solid #3672A5;padding:6px;vertical-align:top;overflow-wrap:anywhere}tr:first-child{background:#dbdbdb;font-weight:bold}</style><h1>Протокол оформления · Нео-Терм</h1>'
    ]
    for k in (
        "version",
        "status",
        "profile",
        "standards",
        "engine",
        "fonts",
        "inputs",
        "directory",
        "timing",
    ):
        result.append("<p>" + esc(data[k]) + "</p>")
    result.append(
        "<h2>Сходимость · "
        + str(len(data["pages"]))
        + " стр.</h2><table>"
        + row(
            [
                "Факт",
                "Документ",
                "Обозначение",
                "Стр. источника",
                "Лист до / после",
                "Расчёт",
                "Штамп",
                "Ведомость",
                "Содержание",
                "Размер, мм",
            ]
        )
    )
    for s in data["pages"]:
        result.append(
            row(
                [
                    s["page"],
                    s["source"],
                    s["code"],
                    s["original"] or "—",
                    str(s["sheet"]) + " / " + str(s["sheetNow"]),
                    s.get("expected", "—"),
                    s["stamp"],
                    s.get("registered", "—"),
                    ", ".join(s["toc"]),
                    f"{s['width'] * 25.4 / 72:.0f} × {s['height'] * 25.4 / 72:.0f}",
                ]
            )
        )
    result.append(
        "</table><h2>Изменения и замечания</h2><table>"
        + row(["Код", "Автор", "Стр.", "Место", "Было", "Стало", "Основание", "Профиль", "Статус"])
    )
    for item in data["items"]:
        result.append(
            row(
                [
                    item.get(k, "")
                    for k in (
                        "code",
                        "author",
                        "page",
                        "place",
                        "before",
                        "after",
                        "reason",
                        "basis",
                        "level",
                    )
                ]
            )
        )
    result.append("</table></html>")
    (out / "protocol.html").write_text("".join(result), encoding="utf-8")


def publish(folder, out, progress):
    """Не публикует промежуточную версию до завершения всех проходов."""
    import time

    started = time.monotonic()
    meta = read(folder / "meta.json")
    req = read(out / "request.json")
    parts = validate_request(meta, req)
    for part, original in zip(
        parts, [next(u for u in meta["units"] if u["id"] == part["id"]) for part in parts]
    ):
        part.update(source_code=original["code"], source_sheet=original["sheet"])
        if not part.get("caption") and original.get("caption"):
            part["caption"] = original["caption"]
        if part["role"] != "drawing":
            if req.get("standard") != "2026" or part["code"] == part["source_code"] == next(
                (f["value"] for f in meta["fields"] if f["key"] == "code"), ""
            ):
                part["code"] = ""
        elif part.get("existing_stamp"):
            part["stamp"] = True
    audit = Audit(req)
    progress("Оформление текста, таблиц и реквизитов")
    doc, sections, entries = assemble(folder, out, parts, audit)
    if req["gost"]:
        import json

        from infrastructure.studio_word import xml

        setting = doc.settings.element
        variables = setting.find(qn("w:docVars"))
        if variables is None:
            variables = xml("docVars")
            setting.append(variables)
        for node in variables.findall(qn("w:docVar")):
            if node.get(qn("w:name")) in ("StudioRecords", "StudioMap"):
                variables.remove(node)
        variables.append(
            xml(
                "docVar",
                name="StudioMap",
                val=json.dumps(
                    [
                        {
                            k: p.get(k)
                            for k in (
                                "id",
                                "role",
                                "page",
                                "source_sheet",
                                "code",
                                "sheet",
                                "caption",
                            )
                        }
                        for p in parts
                    ],
                    ensure_ascii=False,
                ),
            )
        )
        variables.append(
            xml("docVar", name="StudioRecords", val=json.dumps(req["values"], ensure_ascii=False))
        )
    audit.verify(meta, parts)
    section_styles(doc, sections, audit, max(2, len(sections)))
    refs = set(doc.element.xpath(".//w:headerReference/@r:id|.//w:footerReference/@r:id"))
    for rel in list(doc.part.rels.values()):
        if rel.reltype.endswith(("/header", "/footer")) and rel.rId not in refs:
            doc.part.drop_rel(rel.rId)
    target = out / "result.docx"
    last = None
    for attempt in range(1, 5):
        progress(f"Вёрстка и сверка страниц · проход {attempt}")
        doc.save(target)
        path = office(target, out)
        with pdf.open(path) as result:
            if not 0 < len(result) <= MAX_PAGES:
                raise DocumentError("Превышено допустимое число страниц.")
            names, pages = anchors(result, audit.blocks)
            current = (
                len(result),
                [b["page"] for b in entries],
                {k: v.get("page") for k, v in names.items() if k.startswith("NTUnit")},
            )
            if current == last:
                break
            if req.get("standard") == "2026" and req["gost"]:
                if page_numbers(sections, names, len(result)):
                    refresh(doc, sections, audit)
                    offsets = {u["id"]: u.get("offset", 0) for u in sections}
                    for b in entries:
                        b["sheet"] = b["page"] - offsets[b["unit"]]
                else:
                    audit.issue("ВЕД-05", "Границы", "Не удалось измерить начало документа.", True)
            update(doc, entries, len(result))
            last = current
    else:
        audit.issue("ВЕД-05", "Весь том", "За четыре прохода нумерация не стабилизировалась.", True)
    progress("Проверка ссылок и сборка предпросмотра")
    with pdf.open(path) as result:
        summary, fonts = verify_pdf(result, doc, sections, entries, audit, names, pages)
        result.save(out / "document.pdf", garbage=4, deflate=True)
    path.unlink()
    with pdf.open(out / "document.pdf") as delivered:
        if req["gost"] and entries and any(u["role"] == "toc" for u in sections):
            printed = Counter(
                link.get("page", -1) + 1
                for i, page in enumerate(delivered)
                if summary[i]["role"] == "toc"
                for link in page.get_links()
            )
            if printed != Counter(b["page"] for b in entries):
                audit.issue(
                    "ОГЛ-03",
                    "Содержание",
                    "Переходы в итоговом PDF расходятся с целевыми страницами.",
                    True,
                )
                audit.items[-1]["page"] = next(
                    (s["page"] for s in summary if s["role"] == "toc"), 1
                )
        for i, page in enumerate(delivered):
            scale = min(3, 1850 / max(page.rect.width, page.rect.height))
            page.get_pixmap(matrix=pdf.Matrix(scale, scale)).save(out / f"{i + 1}.png")
    errors = [x for x in audit.items if x["level"] == BLOCK]
    report = dict(
        version="Студия "
        + (PILOT["revision"] if req.get("standard") == "2026" else PROFILE["version"])
        + " · версия "
        + str(req["revision"]),
        status="Выпуск заблокирован" if errors else "Оформлено",
        profile="ГОСТ "
        + ("вкл." if req["gost"] else "выкл.")
        + " · Нео-Терм "
        + ("вкл." if req["brand"] else "выкл."),
        standards=(
            ", ".join(
                PILOT["editions"].values()
                if req.get("standard") == "2026"
                else PROFILE["standards"]
            )
            + ". "
            + PROFILE["approval"]
        )
        if req["gost"]
        else "Без добавления форм",
        engine=subprocess.check_output(["soffice", "--version"], text=True, timeout=10).strip(),
        fonts=", ".join(fonts),
        inputs=", ".join(dict.fromkeys(u["name"] for u in parts)),
        directory="Справочник " + (meta["directory"] or "не подключён") + " " + meta["project"],
        timing=f"Оформление {time.monotonic() - started:.1f} с. Проходов {attempt}.",
        outline=audit.outline,
        objects=audit.objects,
        items=audit.items,
        pages=summary,
    )
    protocol(out, report)
    write(out / "audit.json", report)
    write(
        out / "result.json",
        dict(
            pages=summary,
            outline=audit.outline,
            issues=[x for x in audit.items if x["level"] in (BLOCK, NOTICE)],
            blocked=bool(errors),
            pdf=req["pdf"],
            count=len(audit.items),
            timing=report["timing"],
        ),
    )
