"""Структурная разметка, осторожные правки и протокол с адресами до и после вёрстки."""

import re
from collections import defaultdict

from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT as VA
from docx.enum.text import WD_ALIGN_PARAGRAPH as Align
from docx.enum.text import WD_TAB_ALIGNMENT
from docx.shared import Mm, Pt

from domain.documentation import (
    STANDARD,
    TITLE,
    heading,
    missing_columns,
    normalize,
    sheet_issues,
)
from infrastructure.import_jobs import read
from infrastructure.studio_inputs import ASSETS, PROFILE
from infrastructure.studio_word import HEADINGS, NT, bookmark, borders, field, numbering, put

RULES = read(ASSETS / "rules.json")
BLOCK = "блокирует выпуск"
NOTICE = "проверить"


class Audit:
    """События принадлежат конкретной версии, только в хранилище владельца."""

    def __init__(self, req):
        """Сохраняет историю ручных изменений."""
        self.req = req
        self.v = req["values"]
        self.items = list(req["history"])
        self.blocks = []
        self.unit = {}
        self.current = ""
        self.norms = defaultdict(set)
        self.abbr = set()
        self.definitions = dict(PROFILE["abbreviations"])
        self.units = defaultdict(set)
        self.refs = {}
        self.paragraphs = []
        self.specs = 0

    def add(self, code, place, before="", after="", reason="", level="оформлено", block=""):
        """Одно наблюдение с местом, старым и новым значением и основанием."""
        self.items.append(
            dict(
                code=code,
                place=place,
                before=str(before),
                after=str(after),
                reason=reason or RULES.get(code, ""),
                level=level,
                author="Студия",
                unit=self.unit.get("id", ""),
                block=block or self.current,
            )
        )

    def issue(self, code, what, reason, hard=False):
        """Отделяет замечание от запрета скачать."""
        self.add(code, what, reason=reason, level=BLOCK if hard else NOTICE)

    def verify(self, meta, parts):
        """Проверяет применимые формы по фактически выбранным входам."""
        for unit in parts:
            self.unit = unit
            for note in unit["notes"]:
                if note.startswith("Нет читаемого") and unit["role"] == "drawing":
                    continue
                self.issue(
                    "ВХОД-01",
                    unit["name"],
                    note,
                    note.startswith(("Есть исправления", "Потеря", "Нет читаемого", "Повреждена")),
                )
            if unit["role"] == "drawing":
                for note in unit["checks"]:
                    self.issue("ГЧ-01", unit["name"], note)
            if unit["role"] in ("text", "offer") and unit.get("stamp") and not unit.get("page"):
                self.issue("ОСН-04", unit["name"], "Проверьте исходные штампы и их принадлежность.")
        self.unit = {}
        if not self.req["gost"]:
            return
        for f in meta["fields"]:
            value = self.v.get(f["key"], "").strip()
            if (f["required"] or len(f["options"]) > 1) and not value:
                self.issue(
                    {
                        "volume": "ТИТ-05",
                        "agreed": "ТИТ-02",
                        "agreeDate": "ТИТ-02",
                        "agreeOrg": "ТИТ-02",
                    }.get(f["key"], "ТИТ-07" if f["options"] else "ТИТ-01"),
                    f["label"],
                    "Заполните или уточните реквизит.",
                    True,
                )
            if value and f["options"]:
                self.add(
                    "ТИТ-07",
                    f["label"],
                    " / ".join(f["options"]),
                    value,
                    "Единый реквизит титула. " + f["options"].get(value, "Уточнил проектировщик."),
                )
        for code, problem in sheet_issues(parts):
            self.issue(
                "ВЕД-05",
                code or "Листы ГЧ",
                problem + ". Проверьте соответствие в списке файлов.",
                True,
            )
        drawing_index = next((i for i, p in enumerate(parts) if p["role"] == "drawing"), None)
        register_index = next((i for i, p in enumerate(parts) if p["role"] == "register"), None)
        if (
            drawing_index is not None
            and register_index is not None
            and register_index > drawing_index
        ):
            self.issue(
                "ВЕД-01", "Ведомость", "Перенесите ведомость перед первым графическим листом.", True
            )
        if sum(p["role"] == "title" for p in parts) > 1:
            self.issue("ТИТ-07", "Титул", "Выберите один титул комплекта.", True)
        if self.v.get("kind") and not re.search("рабоч|проектн", self.v["kind"], re.I):
            self.issue(
                "ОСН-13", "Стадия", "Уточните вид документации или отключите формы ГОСТ.", True
            )
        for code, value in enumerate(
            [
                "реквизиты титула",
                self.v.get("agreed"),
                self.v.get("approval") or "Гриф не задан и не добавлен",
                self.v.get("copy") or "Экз. № ____",
                self.v.get("volume"),
                self.v.get("kind"),
            ],
            1,
        ):
            if value:
                self.add(f"ТИТ-{code:02d}", "Титульный лист", after=value)

    def findings(self, text, mode, location, level):
        """Не исправляет содержание инженерного решения без подтверждения."""
        for standard in re.findall(STANDARD, text):
            self.norms[mode].add(standard)
            if "155.1330." in standard:
                self.issue("СНД-06", location, "Сверьте обозначение СП с оригиналом.")
        if mode == "list" and re.fullmatch(STANDARD, text.strip("–—-• .;")):
            self.issue("СНД-01", location, "Добавьте наименование нормативного документа.")
        if mode == "list" and re.search("закон|постановление|приказ", text, re.I):
            self.issue("СНД-03", location, "Перенесите НПА в библиографию.")
        if re.search(r"\b(?:СОУЭ|АПС|ЗКСПС|СПЗ|МГН)\b", text):
            self.abbr.update(re.findall(r"\b(?:СОУЭ|АПС|ЗКСПС|СПЗ|МГН)\b", text))
        m = re.fullmatch(r"([А-ЯЁ]{2,12})\s+[–—-]\s+(.{4,160})", text)
        if m:
            self.definitions[m[1]] = m[2]
        if level and re.search(
            r"общие положения|общая часть|основные технические решения|информация об ИРД|условная отметка|основные ТЭП",
            text,
            re.I,
        ):
            self.issue(
                "ТЕК-06", location, "Проверьте принадлежность заголовка профилю. Текст сохранён."
            )
        if re.search(r"\S\^\S", text):
            self.issue("ТЕК-09", location, "Проверьте степень в редакторе формул.")
        if re.search(r"\bСО\b", text) and not re.search(
            r"оксид углерода|угарный газ|концентрация|содержание", text, re.I
        ):
            self.issue(
                "ЧИС-11", location, "Проверьте обозначение СО. Это может быть система отопления."
            )
        if re.search("Ø|∅|⌀", text):
            self.issue(
                "ЧИС-10", location, "Сверьте наружный диаметр. Автоподстановка DN недопустима."
            )
        if re.search(r"(?<![\d\s])\s+м[²2]\b", text) and not re.search(r"\d\s*м[²2]", text):
            self.issue("ЧИС-14", location, "Сверьте числовое значение площади.")
        if m := re.search(r"^([^:=]{2,50})\s*[:=]\s*[\d.,]+\s*(мм|м|кг|МПа|Па|кВт|Вт)\b", text):
            self.units[m[1].casefold()].add(m[2])
        if re.match(r"^Приложение\s", text, re.I) and not re.fullmatch("Приложение [А-Я]", text):
            self.issue(
                "ВЕД-06", location, "Сверьте букву и вынесите наименование на следующую строку."
            )
        if re.match(r"^\d+(?:\.\d+)*\s", text) and len(text) > 155 and not text.endswith("."):
            self.issue("ТЕК-05", location, "Проверьте границы пункта.")
        if text.lower().startswith(("при этом", "а также")):
            self.issue("ТЕК-11", location, "Сверьте связь с предыдущим перечислением.")

    def finish(self):
        """Двусторонняя сверка перечня, единиц и подтверждённых сокращений."""
        self.current = ""
        self.unit = {}
        if not self.req["gost"]:
            return
        if not self.norms["list"]:
            self.issue(
                "СНД-01", "Перечень СНД", "Проверьте состав ссылочных нормативных документов."
            )
        for item in sorted(self.norms["list"] ^ self.norms["body"]):
            self.issue(
                "СНД-04",
                item,
                "Не найдено в тексте" if item in self.norms["list"] else "Добавьте документ в СНД.",
            )
        if len([v for v in set.union(*self.norms.values()) if "70628.2" in v]) > 1:
            self.issue("СНД-06", "Перечень СНД", "Уточните единую редакцию ГОСТ Р 70628.2.")
        for item in sorted(self.abbr - self.definitions.keys()):
            self.issue("СОК-02", item, "Не найдено подтверждённое раскрытие.")
        for item, units in self.units.items():
            if len(units) > 1:
                self.issue("ЧИС-12", item, "Сверьте единицы " + ", ".join(sorted(units)))
        for paragraph in self.paragraphs:
            self.crossrefs(paragraph)

    def crossrefs(self, p):
        """Формирует REF для однозначных целей, не разворачивая сложные поля."""
        if len(p.runs) != 1 or not simple(p):
            return
        targets = [
            (m, self.refs.get((m[1][:3].lower(), m[2])))
            for m in re.finditer(
                r"(?i)\b(раздел[ае]?|таблиц[аеуы]|формул[аеуы]|лист[ае]?)\s+\(?(\d+(?:\.\d+)*)\b",
                p.text,
            )
        ]
        if not targets:
            return
        text = p.text
        if any(not match for _, match in targets):
            return
        p.runs[0].clear()
        offset = 0
        for m, target in targets:
            p.add_run(text[offset : m.start(2)])
            field(p, "REF " + target + r" \h", m[2])
            offset = m.end(2)
        p.add_run(text[offset:])

    def record(self, p, key, location, level=0):
        """Фиксирует логический блок, а не позицию текста на растровой странице."""
        editable = simple(p) and len(p.text) < 4000
        if editable and key in self.req["edits"]:
            replace(p, self.req["edits"][key])
        if not p.text.strip():
            return
        bookmark(p, key, 20000 + len(self.blocks))
        self.blocks.append(
            dict(
                id=key,
                text=p.text,
                level=level,
                place=location,
                unit=self.unit["id"],
                editable=editable,
            )
        )
        number = re.search(r"\((\d+(?:\.\d+)*)\)\s*$", p.text)
        if self.req["gost"] and number and ("=" in p.text or p._p.xpath(".//m:oMath")):
            ref = ("фор", number[1])
            if ref in self.refs:
                self.refs[ref] = None
            elif p.runs and (m := re.search(r"\((\d+(?:\.\d+)*)\)\s*$", p.runs[-1].text)):
                suffix = p.runs[-1].text
                p.runs[-1].text = suffix[: m.start(1)]
                p._p.append(put_marker("bookmarkStart", key + "N", 40000 + len(self.blocks)))
                p.add_run(m[1])
                p._p.append(put_marker("bookmarkEnd", None, 40000 + len(self.blocks)))
                p.add_run(suffix[m.end(1) :])
                self.refs[ref] = key + "N"
                p.alignment = Align.CENTER
                p.paragraph_format.tab_stops.add_tab_stop(Mm(168), WD_TAB_ALIGNMENT.RIGHT)
                self.add("ТЕК-08", location, after="Номер формулы связан с текстом")
        elif (
            self.req["gost"]
            and (m := re.match(r"(?:Т\s*а\s*б\s*л\s*и\s*ц\s*а\s+)?(\d+(?:\.\d+)*)\b", p.text, re.I))
            and (level or p.text.lower().startswith("т"))
            and simple(p)
        ):
            k = m[1]
            ref = ("раз" if level else "таб", k)
            if ref in self.refs:
                self.refs[ref] = None
            elif len(p.runs) == 1 and p.runs[0].text == p.text:
                raw = p.text
                p.runs[0].text = raw[: m.start(1)]
                p._p.append(put_marker("bookmarkStart", key + "N", 40000 + len(self.blocks)))
                p.add_run(k)
                p._p.append(put_marker("bookmarkEnd", None, 40000 + len(self.blocks)))
                p.add_run(raw[m.end(1) :])
                self.refs[ref] = key + "N"
        elif not level:
            self.paragraphs.append(p)


def put_marker(tag, name, index):
    """Формирует парные якоря локального номера."""
    from infrastructure.studio_word import xml

    return xml(tag, id=index, **({"name": name} if name else {}))


def simple(p):
    """Исключает формулы, поля, рисунки и ссылки из прямой перезаписи."""
    return not p._p.xpath(
        ".//w:fldChar|.//w:instrText|.//w:drawing|.//w:pict|.//w:hyperlink|.//m:oMath|.//w:br|.//w:footnoteReference|.//w:object|.//w:sdt"
    )


def replace(p, text):
    """Меняет только строку; разбиение на части сохраняется до изменённого фрагмента."""
    if p.text == text:
        return
    if not p.runs:
        p.add_run(text)
        return
    if len(p.runs) == 1:
        p.runs[0].text = text
        return
    from difflib import SequenceMatcher

    before = p.text
    offsets = []
    chunks = [""] * len(p.runs)
    for i, r in enumerate(p.runs):
        offsets.extend([i] * len(r.text))
    for op, a, b, x, y in SequenceMatcher(None, before, text, autojunk=False).get_opcodes():
        if op == "equal":
            for j in range(a, b):
                chunks[offsets[j]] += before[j]
        elif op != "delete":
            chunks[offsets[min(a, len(offsets) - 1)] if offsets else 0] += text[x:y]
    for r, value in zip(p.runs, chunks):
        if r.text != value:
            r.text = value


def set_style(p, name):
    """Удаляет только конкурирующее прямое оформление, сохраняет индексы и выделения."""
    p.style = name
    props = p._p.get_or_add_pPr()
    for n in props.xpath("./w:ind|./w:spacing|./w:jc|./w:outlineLvl|./w:shd"):
        props.remove(n)
    for n in p._p.xpath(
        "./w:r/w:rPr/w:rFonts|./w:r/w:rPr/w:sz|./w:r/w:rPr/w:szCs|./w:r/w:rPr/w:color"
    ):
        n.getparent().remove(n)


def process_paragraphs(doc, audit, brand, gost):
    """Применяет настройки профиля к пользовательскому содержанию, исключая готовые поля."""
    prefix = "NTU" + audit.unit["id"]
    paragraphs = doc.paragraphs
    mode = "body"
    terms = None
    exists = False
    list_id = None
    for i, p in enumerate(paragraphs):
        key = prefix + "B" + str(i)
        audit.current = key
        location = f"Абзац {i + 1}"
        value = p.text.strip()
        if not value:
            if gost and p._p.xpath(".//m:oMath"):
                p.alignment = Align.CENTER
                p.paragraph_format.tab_stops.add_tab_stop(Mm(168), WD_TAB_ALIGNMENT.RIGHT)
                audit.add("ТЕК-08", location, after="Формула по центру")
            continue
        if (p.style.name or "").lower().startswith(("toc", "оглавление")) and not gost:
            continue
        old = p.style.name
        level = heading(value, old, PROFILE["profiles"], audit.v.get("code", ""))
        if re.search("обозначения и сокращения", value, re.I):
            exists = True
            if terms is not None and gost:
                audit.issue("СОК-01", location, "Поместите раздел сокращений перед терминами.")
        if re.search("термины и определения", value, re.I) and level:
            terms = p
        if re.match(r"^[-–—•]?\s*" + STANDARD, value) and mode == "list":
            level = 0
        elif level:
            mode = "list" if "ссылочные нормативные документы" in value.lower() else "body"
        is_list = re.match(r"^[-•–]\s+", value)
        caption = re.match(r"(?i)^таблица\s+([\d.]+)\s*[-–—:]\s*", value)
        if gost:
            audit.findings(value, mode, location, level)
        if not brand and not gost:
            audit.record(p, key, location, level)
            continue
        name = NT if brand else "Normal"
        if level:
            name = HEADINGS[level - 1] if brand else "Heading " + str(level)
        if gost and audit.unit["role"] in ("register", "spec") and level:
            name = "Title"
            level = 0
        if caption:
            name = "Caption"
            level = 0
        if "титул 2" in old.lower() or old == "НТ Второй заголовок титула":
            name = "НТ Второй заголовок титула" if brand else "Title"
            level = 0
        elif old in ("Title", "НТ Основной заголовок", "*НТ Титул"):
            name = "НТ Основной заголовок" if brand else "Title"
            level = 0
        if mode == "list" and not level:
            remove_numbering(p)
        elif is_list or "bullet" in old.lower() or "точк" in old.lower():
            name = (
                ("НТ точки под точками" if ("2" in old or "под" in old) else "НТ точки")
                if brand
                else "List Bullet"
            )
            remove_numbering(p)
        elif brand and ("List Number" in old or (not level and p._p.xpath("./w:pPr/w:numPr"))):
            if list_id is None:
                list_id = numbering(doc, False, True)
            p._p.get_or_add_pPr().get_or_add_numPr().get_or_add_numId().val = list_id
        else:
            list_id = None
        if simple(p):
            updated = value
            if gost:
                for code, prev, new in normalize(updated):
                    audit.add(code, location, prev, new)
                    updated = new
                if level:
                    updated = re.sub(r"^(\d+(?:\.\d+)*)\.(?=\s)", r"\1", updated).rstrip(".;")
                    if updated != value:
                        audit.add("ТЕК-03", location, value, updated)
                if mode == "list" and not level:
                    updated = re.sub(r"^[-–—•]\s*", "", updated).rstrip(".;")
                    if updated != value:
                        audit.add("СНД-02", location, value, updated)
                if caption:
                    updated = (
                        "Т а б л и ц а " + caption[1].rstrip(".") + " — " + updated[caption.end() :]
                    )
                    for code in ["ТАБ-01", "ТАБ-02"]:
                        audit.add(code, location, value, updated)
                if updated.lower().startswith("где:"):
                    updated = "где" + updated[4:]
                    audit.add("ТЕК-08", location, value, updated)
            if is_list and mode != "list":
                updated = updated[is_list.end() :]
                if gost:
                    before = i and re.match(r"^[-•–]\s+", paragraphs[i - 1].text.strip())
                    following = i + 1 < len(paragraphs) and re.match(
                        r"^[-•–]\s+", paragraphs[i + 1].text.strip()
                    )
                    if (
                        following
                        or before
                        or i
                        and paragraphs[i - 1].style.name in ("List Bullet", "НТ точки")
                    ):
                        updated = updated.rstrip(".;") + (";" if following else ".")
                    else:
                        audit.issue("ТЕК-07", location, "Одиночный элемент перечня.")
                audit.add("ТЕК-07" if gost else "НТ-01", location, value, updated)
            if updated != value:
                replace(p, updated)
        set_style(p, name)
        if value.lower().startswith("где"):
            p.paragraph_format.first_line_indent = Mm(0)
        if level:
            for c, setting in [
                ("ТЕК-01", name),
                ("ТЕК-02", "лесенка" if brand else "12,5 мм"),
                ("ТЕК-04", "12 / 6 пт"),
            ]:
                audit.add(c if gost else "НТ-02", location, old, setting)
        elif name != old:
            audit.add("ТЕК-10" if gost else "НТ-03", location, old, name)
        audit.record(p, key, location, level)
    if gost and not exists and terms is not None and audit.definitions:
        h = terms.insert_paragraph_before(
            "Обозначения и сокращения", HEADINGS[0] if brand else "Heading 1"
        )
        audit.record(h, prefix + "A", "Обозначения", 1)
        if audit.blocks[-1]["id"] == prefix + "A":
            entry = audit.blocks.pop()
            index = next(
                (
                    i
                    for i, b in enumerate(audit.blocks)
                    if b["unit"] == audit.unit["id"] and b["text"] == terms.text
                ),
                len(audit.blocks),
            )
            audit.blocks.insert(index, entry)
        for k, v in sorted(audit.definitions.items()):
            terms.insert_paragraph_before(k + " — " + v, NT if brand else "Normal")
        audit.add("СОК-01", "Перед терминами", after=", ".join(audit.definitions))


def remove_numbering(p):
    """Избегает двойных маркеров и автонумерации СНД."""
    for node in p._p.xpath("./w:pPr/w:numPr"):
        node.getparent().remove(node)


def process_tables(doc, audit, brand, gost):
    """Оформляет в том числе вложенные и составные заголовки таблиц."""
    from docx.table import Table, _Cell

    prefix = "NTU" + audit.unit["id"]
    for i, element in enumerate(doc.element.body.xpath(".//w:tbl")):
        table = Table(element, doc)
        place = f"Таблица {i + 1}"
        audit.current = ""
        # Ручная правка заголовка тоже проходит проверку обязательных граф.
        if audit.req["edits"]:
            for j, row in enumerate(table.rows):
                for k, tc in enumerate(row._tr.tc_lst):
                    for b, paragraph in enumerate(_Cell(tc, table).paragraphs):
                        value = audit.req["edits"].get(f"{prefix}T{i}R{j}C{k}B{b}")
                        if value is not None and simple(paragraph):
                            replace(paragraph, value)
        first = [[c.text for c in row.cells] for row in table.rows[:3]]
        if not first:
            continue
        head = " ".join(first[0]).lower()
        prev = element.getprevious()
        caption = "".join(prev.xpath(".//*[local-name()='t']/text()")) if prev is not None else ""
        if gost and ("стадия" in head and "листов" in head):
            audit.issue(
                "ОСН-04",
                place,
                "Обнаружена основная надпись в тексте. Удалите дубликат в исходнике.",
                True,
            )
        spec = gost and (
            TITLE.match(caption) or (audit.unit["role"] == "spec" and (i == 0 or "поз" in head))
        )
        if spec:
            audit.specs += 1
            missing = missing_columns(first)
            if missing:
                audit.issue("СПЕЦ-01", place, "Добавьте графы формы 1: " + ", ".join(missing), True)
            else:
                audit.add("СПЕЦ-01", place, after="Присутствуют все девять граф")
        if not brand and not gost:
            for j, row in enumerate(table.rows):
                for k, tc in enumerate(row._tr.tc_lst):
                    for b, p in enumerate(_Cell(tc, table).paragraphs):
                        audit.record(
                            p,
                            f"{prefix}T{i}R{j}C{k}B{b}",
                            f"{place}, строка {j + 1}, графа {k + 1}",
                        )
            continue
        table.style = "Table Grid"
        borders(table._tbl.tblPr, brand)
        for code, val in [
            ("ТАБ-03", "10 пт"),
            ("ТАБ-04", "Головка по центру"),
            ("ТАБ-05", "Выравнивание по типу"),
            ("ТАБ-07", "Повтор головки"),
            ("ТАБ-10", "Запрет переносов"),
        ]:
            audit.add(code if gost else "НТ-04", place, after=val)
        previous = {}
        decimals = defaultdict(set)
        for j, row in enumerate(table.rows):
            if brand:
                row.height = Mm(6)
            props = row._tr.get_or_add_trPr()
            put(props, "cantSplit")
            header = j == 0 or (j < 3 and bool(row._tr.xpath("./w:trPr/w:tblHeader")))
            if header:
                put(props, "tblHeader")
            cols = row._tr.tc_lst
            for k, tc in enumerate(cols):
                cell = _Cell(tc, table)
                if tc.xpath("./w:tcPr/w:vMerge[not(@w:val) or @w:val='continue']"):
                    continue
                cell.vertical_alignment = VA.CENTER
                if brand and header:
                    put(tc.get_or_add_tcPr(), "shd", fill="DBDBDB")
                for b, p in enumerate(cell.paragraphs):
                    key = f"{prefix}T{i}R{j}C{k}B{b}"
                    audit.current = key
                    location = f"{place}, строка {j + 1}, графа {k + 1}"
                    value = p.text.strip()
                    name = "Table Head" if header else "Table Text"
                    set_style(p, NT if brand else name)
                    p.paragraph_format.first_line_indent = Mm(0)
                    p.paragraph_format.space_after = Pt(0)
                    p.alignment = (
                        Align.CENTER
                        if header or (not brand and re.fullmatch(r"[\d., +–—/-]+|[А-Яа-я]", value))
                        else Align.LEFT
                    )
                    if header:
                        for soft in p._p.xpath(".//w:softHyphen"):
                            soft.getparent().remove(soft)
                        put(p._p.get_or_add_pPr(), "suppressAutoHyphens")
                        for run in p.runs:
                            run.bold = True
                    if (
                        not header
                        and len(cols) == 1
                        and value
                        and not value.startswith("Примечание")
                    ):
                        for run in p.runs:
                            run.bold = False
                            run.underline = True
                        audit.add("ТАБ-06", location, after="Подчёркнуто")
                    if simple(p) and gost:
                        if spec and "ориентировочно" in value.lower():
                            audit.issue(
                                "СПЕЦ-02", location, "Уточните окончательное значение.", True
                            )
                        updated = value
                        if (
                            header
                            and value.endswith(".")
                            and not re.search(r"\b(?:Поз|Ед|шт|Прим|изм)\.$", value)
                        ):
                            updated = value.rstrip(".")
                            audit.add("ТАБ-12", location, value, updated)
                        if (
                            not value
                            and len(cell.paragraphs) == 1
                            and not cell.tables
                            and not header
                        ):
                            updated = "—"
                            audit.add("ТАБ-08", location, value, updated)
                        if previous.get(k) == value and len(value) > 4 and value != "То же":
                            audit.issue("ТАБ-08", location, "Проверьте допустимость «То же».")
                        previous[k] = value
                        if (
                            j < len(table.rows) - 1
                            and value.lower().startswith("примечание")
                            and not header
                        ):
                            audit.issue(
                                "ТАБ-09",
                                location,
                                "Перенесите примечание в последнюю строку.",
                                bool(spec),
                            )
                        if re.fullmatch(r"\d+,\d+", value):
                            decimals[k].add(len(value.partition(",")[2]))
                        for code, prior, new in normalize(updated):
                            audit.add(code, location, prior, new)
                            updated = new
                        if updated != value:
                            replace(p, updated)
                    audit.record(p, key, location)
        if any(len(v) > 1 for v in decimals.values()):
            audit.issue("ТАБ-11", place, "Сверьте точность значений. Округление не применялось.")
        if element.xpath(".//w:vMerge"):
            audit.issue(
                "ТАБ-13", place, "Проверьте видимость объединённых ячеек на границе листов."
            )
        if element.getnext() is not None and "".join(
            element.getnext().xpath(".//*[local-name()='t']/text()")
        ).lower().startswith("примечание"):
            audit.issue("ТАБ-09", place, "Примечание расположено после таблицы.", bool(spec))
