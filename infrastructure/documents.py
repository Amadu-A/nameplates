"""Чтение цифровой РД и приложений в отдельном ограниченном процессе."""

import re
from collections import Counter

import pymupdf as pdf

from application.supply import flat_positions, positions
from infrastructure.connections import extract
from infrastructure.drawing import box_union, geometry, wordlist
from infrastructure.pages import is_scheme
from infrastructure.views import measure_views
from infrastructure.word import read_word

STAMP = re.compile(r"(?<!\w)[А-ЯA-Z]{1,6}\d*[-.\d]+-(?:ТМ|TM)[\d-]*(?!\w)", re.I)
MARK = re.compile(r"(?:Нео[- ]Терм\s+АТП\S+|Термик\s+УУТЭ\S+)", re.I)
NUMBER = r"\d+(?:[.,]\d+)?"


def match_words(words, expression):
    """Связывает совпадения содержимого с областью в отображаемых координатах."""
    text = " ".join(t for b, t in words)
    for m in re.finditer(expression, text, re.I):
        left = text[: m.start()].count(" ")
        boxes = [b for b, t in words[left : left + 1 + m[0].count(" ")]]
        if boxes:
            yield dict(text=m[0], box=box_union(boxes)), m


def sheet_number(words, w, h):
    """Находит номер в колонке «Лист» штампа независимо от порядка PDF."""
    headers = [b for b, t in words if t == "Лист" and b[0] > 0.75 * w and b[1] > 0.75 * h]
    hits = {
        q
        for b in headers
        for bb, q in words
        if q.isdigit()
        and 0 < bb[1] - b[3] < 0.05 * h
        and abs((bb[0] + bb[2] - b[0] - b[2]) / 2) < 0.011 * w
    }
    return hits.pop() if len(hits) == 1 else None


def supporting(words, page):
    """Извлекает строки таблицы комплектации, групповые нагрузки и графики ТКП."""
    rows = []
    for ev, m in match_words(
        words,
        r"\b(\d+)\s+(Модул\w+(?:\s+[\w()-]+){1,13}?)\s+(" + MARK.pattern + r")\s+([1-9]\d?)\s+шт",
    ):
        rows.append(
            dict(
                **ev,
                page=page,
                kind="product",
                position=m[1],
                description=m[2],
                mark=m[3],
                quantity=int(m[4]),
            )
        )
    for ev, m in match_words(
        words, r"Q\s*(СО|СВ|ГВС)\s*(max|ср\.?)\s*=\s*(" + NUMBER + r")\s*Гкал/ч"
    ):
        rows.append(
            dict(**ev, page=page, kind="heat_load", system=m[1].upper(), regime=m[2], value=m[3])
        )
    for ev, m in match_words(
        words,
        r"Температурный график (теплосети|системы отопления|системы вентиляции)(?:, (лето|зима))?\s+[ТT₁₂12/]+\s*=\s*("
        + NUMBER
        + r")/("
        + NUMBER
        + r")\s*°[СC]",
    ):
        system = {"теплосети": "ТС", "системы отопления": "СО", "системы вентиляции": "СВ"}[
            m[1].lower()
        ]
        for key, val in (("temp_supply", m[3]), ("temp_return", m[4])):
            rows.append(dict(**ev, page=page, kind=key, system=system, regime=m[2], value=val))
    return rows


def affected_sheets(text, hit):
    """Читает колонку листов разрешения, проверяет границы диапазонов."""
    if not hit:
        return []
    refs = [hit[2]] + re.findall(
        r"\d{2}\.\d{2}\.\d{4}\s+" + re.escape(hit[1]) + r"\s+(\d+(?:-\d+)?)\s+\d+\.",
        text[hit.end() :],
    )
    sheets = set()
    for ref in refs:
        for index in ref.split(","):
            if not re.fullmatch(r"\d{1,4}(?:-\d{1,4})?", index):
                return []
            first, _, last = index.partition("-")
            if int(last or first) - int(first) > 180:
                return []
            sheets.update(range(int(first), int(last or first) + 1))
    return sorted(sheets)


def callouts(words, page):
    """Индексирует целые выноски одного вида, включая разрывы токенов и поворот PDF."""
    pattern = r"(?<!\w)(В|К|Из|От)\s+([А-ЯA-Z/]{1,14}\s*\d{0,3})\s*[,;]\s*([ТT]\s*\d+(?:\.\d+)*)\s*[,;]\s*(?:Д\s*[уy]|D\s*N)\s*(\d{1,4})(?!\w)"
    for ev, m in match_words(words, pattern):
        x, y, u, v = ev["box"]
        if min(u - x, v - y) > 36 or max(u - x, v - y) > 360:
            continue
        yield dict(**ev, page=page, name=m[1] + " " + m[2], line=m[3], dn=m[4])


def normalized(tag):
    """Сравнивает полные индексы с учётом кириллических двойников."""
    return re.sub(r"\s+", "", (tag or "").upper()).translate(
        str.maketrans("ABCEHKMOPTX", "АВСЕНКМОРТХ")
    )


def bind_callouts(arrows, index):
    """Связывает обозначение, направление и номер трубы только внутри одной редакции."""
    for arrow in arrows:
        name = normalized((arrow.get("connection") or {}).get("text", ""))
        tag = normalized(arrow["line"])
        if not name or not tag:
            continue
        for item in index:
            code = normalized(item["line"])
            if normalized(item["name"]) != name or code not in {tag, tag.split(".")[0]}:
                continue
            if (arrow["leg"] == "supply") != (code.split(".")[0] == "Т1"):
                continue
            matches = [
                a
                for a in arrows
                if normalized((a.get("connection") or {}).get("text", "")) == name
                and code in {normalized(a["line"]), normalized(a["line"]).split(".")[0]}
            ]
            arrow.setdefault("callouts", []).append(dict(item, weak=len(matches) != 1))


def analyze_pdf(path, limit):
    """Ищет типы листов, идентификаторы, разрешения и признаки принадлежности."""
    with pdf.open(path, filetype="pdf") as doc:
        if doc.needs_pass:
            raise PermissionError
        if not 0 < len(doc) <= limit:
            raise OverflowError
        pages = []
        versions = []

        media = []
        views = []
        catalogue = []
        supply = []
        title = ""
        marks = []
        clues = []
        raster = []
        leaders = []
        withheld = False
        for p in doc:
            n = p.number + 1
            words = wordlist(p)
            if len(words) > 25000:
                raise OverflowError
            text = " ".join(t for b, t in words)
            w, h = p.rect.width, p.rect.height
            sheet = sheet_number(words, w, h)
            if n == 1:
                title = text[:1000]
            if (
                re.search(r"кол[-.\s]*(?:во|иче)", text, re.I)
                and re.search("наименован", text, re.I)
                and (re.search("договор|поставк|заказ|спецификац", title + " " + text[:500], re.I))
                and len(p.get_cdrawings()) < 1800
            ):
                tables = p.find_tables(strategy="lines_strict").tables
                if not tables and "договор" in title.lower():
                    tables = p.find_tables(strategy="text").tables
                for tab in tables[:25]:
                    supply.extend(
                        positions(
                            tab.extract(), title + " " + text[:800], page=n, box=list(tab.bbox)
                        )
                    )
            role = "прочее"
            method = is_scheme(p, words)
            stamp_words = [
                (b, t)
                for b, t in words
                if b[0] > 0.5 * w and b[1] > 0.76 * h and not t.lower().endswith(".dwg")
            ]
            codes = list(match_words(stamp_words, STAMP.pattern))
            codes = {record["text"] for record, _ in codes}
            code = next(iter(codes)) if len(codes) == 1 else None
            if re.search(r"\bне\s+выдан[оаы]?\b", text, re.I):
                withheld = True
            if re.search("разрешение на внесение изменений", text, re.I):
                role = "разрешение"
                hit = re.search(
                    r"Содержание изменени[яй].{0,52}?Примечание\s+(\d+)\s+([\d,-]+)", text, re.I
                )
                versions.append(
                    dict(
                        page=n,
                        stamp=next(iter(STAMP.findall(text)), None),
                        number=int(hit[1]) if hit else None,
                        affected=affected_sheets(text, hit),
                        changes=text[text.lower().find("содержание изменени") :][:1800],
                    )
                )
            if "параметр" in text.lower() and re.search(r"параметр.{0,4}среды", text, re.I):
                role = "общие данные"
                for ev, m in match_words(
                    words, r"\b([ТTВ]\d+(?:\.\d+)*)\s+(Вода|Пар|(?:этилен|пропилен)гликоль)\b"
                ):
                    media.append(dict(**ev, page=n, line=m[1], value=m[2].capitalize(), stamp=code))
            if all(t in text.lower() for t in ("вид спереди", "вид а", "вид б")):
                role = "виды"
                views.append(dict(page=n, stamp=code))
            if method:
                role = "схема"
                if method == "растр":
                    raster.append(n)
            elif role == "прочее" and re.search(r"ведомост|перечень|содержание тома", text, re.I):
                role = "ведомость"
            if code:
                leaders.extend(dict(q, stamp=code) for q in callouts(words, n))
                for ev, m in match_words(stamp_words, MARK.pattern):
                    marks.append(dict(**ev, page=n, stamp=code))
                for ev, m in match_words(
                    words,
                    r"модульн\w* узл\w* насосной станции для ГВС|Управлени[яе] ВАП|ВАП поз\.|обвязки теплообменников СВ|узла регулирования СВ",
                ):
                    clues.append(dict(**ev, page=n, stamp=code))
            if re.search("техническое предложение|наименование оборудования", text, re.I):
                role = "ТКП" if not method else role
                catalogue.extend(supporting(words, n))
            pages.append(
                dict(
                    page=n,
                    sheet=sheet,
                    role=role,
                    method=method,
                    stamp=code,
                    empty=len(words) < 3,
                    width=round(w, 2),
                    height=round(h, 2),
                )
            )
        primary = Counter(
            item["stamp"]
            for item in pages
            if item["role"] in ("общие данные", "схема", "виды") and item["stamp"]
        )
        code = primary.most_common(1)[0][0] if primary else None
        ambiguous = len(primary) > 1 or any(not v["number"] or v["stamp"] != code for v in versions)
        # Учитывать только листы самой позиции, отдельная спецификация может начинаться с 1.
        stamped = {
            int(q["sheet"])
            for q in pages
            if q["stamp"] == code and q["sheet"] and q["sheet"].isdecimal()
        }
        for entry in versions:
            entry["missing"] = sorted(set(entry["affected"]) - stamped)
            if entry["missing"] or not entry["affected"]:
                ambiguous = True
        for item in pages:
            item["modified"] = bool(
                item["stamp"] == code
                and item["sheet"]
                and any(str(i) == item["sheet"] for v in versions for i in v["affected"])
            )
        revision = max([x["number"] or 0 for x in versions], default=0)
        evidence = [m for m in marks if m["stamp"] == code]
        if len({m["text"].rstrip(".;,") for m in evidence}) > 1:
            ambiguous = True
        mark = evidence[0] if evidence else None
        schemes = []
        dimensions = []
        role = "ТКП" if catalogue else "ПД"
        if code and mark:
            role = "РД"
            for item in pages:
                if item["role"] == "схема" and item["stamp"] == code and item["method"] != "растр":
                    pg = doc[item["page"] - 1]
                    geo = geometry(pg)
                    flow = extract(geo)
                    bind_callouts(flow["arrows"], [q for q in leaders if q["stamp"] == code])
                    schemes.append(
                        dict(page=item["page"], frames=[f["box"] for f in geo["frames"]], **flow)
                    )
            for view in views:
                if view["stamp"] != code:
                    continue
                pg = doc[view["page"] - 1]
                for key, group in measure_views(pg, wordlist(pg)).items():
                    dimensions.extend(dict(**entry, page=view["page"]) for entry in group)
            if not any(item["sheet"] and item["stamp"] == code for item in pages):
                ambiguous = True
        if not code and all(p["empty"] for p in pages):
            role = "Скан"
        return dict(
            role=role,
            format="PDF",
            pages=pages,
            stamp=code,
            mark=mark,
            version=revision,
            changes=versions,
            unknown=ambiguous,
            withheld=withheld,
            clues=clues[:40],
            raster=raster,
            schemes=schemes,
            dimensions=dimensions,
            media=[m for m in media if m["stamp"] == code],
            catalogue=catalogue,
            positions=supply[:100] if role != "РД" else [],
        )


def analyze_word(path):
    """Различает опросный лист, спецификацию и прочие документы по содержимому."""
    data = read_word(path)
    body = data.pop("body")
    text = " ".join(s for _, s in body)
    survey = bool(re.search("опросный лист|теплоноситель.{0,30}(?:вода|пар|гликоль)", text, re.I))
    data.update(
        role="ОЛ" if survey else "Word",
        paragraphs=len(body),
        facts=[],
        withheld=bool(re.search(r"\bне\s+выдан[оаы]?\b", text, re.I)),
    )
    data["positions"] = flat_positions(body, text[:2000]) if data["format"] == "DOC" else []
    if data["format"] == "DOCX":
        from infrastructure.word import table_rows

        for index, rows in enumerate(table_rows(path), 1):
            data["positions"].extend(positions(rows, text[:2000], table=index))
        data["positions"] = data["positions"][:100]
    if not survey:
        return data
    for j, (n, t) in enumerate(body):
        if not re.search("Теплоноситель|Гкал/ч|Температурный график|Греющая среда", t, re.I):
            continue
        line = " ".join(s for _, s in body[j : j + 5])[:320]

        def record(key, value, system, raw, mode=None):
            """Привязывает исходную запись к начальному абзацу или ячейке."""
            data["facts"].append(
                dict(paragraph=n, text=raw, kind=key, value=value, system=system, regime=mode)
            )

        if m := re.match(
            r"Теплоноситель\s*[:–-]?\s*(вода|пар|этиленгликоль|пропиленгликоль)\b", line, re.I
        ):
            record("coolant", m[1].capitalize(), "ТС", m[0])
        if m := re.match(
            r"Система.{0,22}?\b(СО|СВ|ГВС)\)?,?\s*Гкал/ч\s*(?:\(кВт\))?\s*(" + NUMBER + r")",
            line,
            re.I,
        ):
            record("heat_load", m[2], m[1], m[0])
        if m := re.match(
            r"Температурный график (ТС|СО|СВ)(?: \(([^)]+)\))?.{0,12}?\s(\d+) (?:Вход|Выход) \(Т([12])\) (\d+) (?:Вход|Выход) \(Т([12])\)",
            line,
            re.I,
        ):
            for value, idx in [(m[3], m[4]), (m[5], m[6])]:
                record("temp_supply" if idx == "1" else "temp_return", value, m[1], m[0], m[2])
    return data


def fragment(path, n, box, full, traces=()):
    """Возвращает ограниченную растровую копию без активных объектов PDF."""
    with pdf.open(path, filetype="pdf") as d:
        page = d[n - 1]
        rect = pdf.Rect(box) & page.rect
        if rect.is_empty:
            raise ValueError
        x = max(rect.width * 0.45, 48)
        y = max(rect.height * 0.55, 35)
        clip = page.rect if full else (rect + (-x, -y, x, y)) & page.rect
        scale = min(9, (2900 if full else 1350) / max(clip.width, clip.height))
        pix = page.get_pixmap(
            matrix=pdf.Matrix(scale, scale), clip=clip, colorspace=pdf.csRGB, annots=False
        )
        from io import BytesIO

        from PIL import Image, ImageDraw

        im = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
        ImageDraw.Draw(im).rectangle(
            tuple((v - clip[j % 2]) * scale + (-3 if j < 2 else 3) for j, v in enumerate(rect)),
            outline="#e1710a",
            width=3,
        )
        for index, line in enumerate(traces):
            pts = tuple(
                (max(-10000, min(10000, v)) - clip[j % 2]) * scale for j, v in enumerate(line)
            )
            draw = ImageDraw.Draw(im)
            draw.line(pts, fill="#0b678b" if index else "#df3126", width=4)
            for x1, y1 in (pts[:2], pts[2:]):
                draw.ellipse((x1 - 5, y1 - 5, x1 + 5, y1 + 5), outline="#0b678b", width=3)
        f = BytesIO()
        im.save(f, format="PNG")
        return f.getvalue()
