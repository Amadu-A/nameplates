"""Независимые признаки потерь в итоговой пагинации."""

import re
from collections import Counter

import pymupdf as pdf

from infrastructure.studio_geometry import PT


def flat(text):
    """Сопоставляет печатные фрагменты независимо от регистра и переносов."""
    return re.sub(r"[\s\u00ad]+", "", text.casefold())


def verify_body(page, part, blocks, audit, form):
    """Проверяет в пределах тела, исключая соседние графы и колонтитулы."""
    footer = {3: 55, 4: 55, 5: 40, 6: 15}.get(form, 0)
    area = pdf.Rect(
        19 * PT if form else 0,
        0,
        page.rect.width,
        page.rect.height - (footer + 4) * PT if footer else page.rect.height,
    )
    spans = [
        s
        for b in page.get_text("dict", flags=pdf.TEXTFLAGS_DICT & ~pdf.TEXT_PRESERVE_IMAGES)[
            "blocks"
        ]
        for line in b.get("lines", [])
        for s in line["spans"]
        if s["text"].strip()
    ]
    body = [s for s in spans if area.contains(pdf.Point(*s["origin"]))]
    text = flat("".join(s["text"] for s in body))
    place = f"Страница {page.number + 1}"
    if form:
        edge = page.rect.height - (footer + 5) * PT
        if any(
            s["origin"][0] > 20 * PT
            and s["origin"][1] < edge
            and s["origin"][1] + s["size"] * 0.18 > edge + 1
            for s in body
        ):
            audit.issue("СВЕРКА-01", place, "Текст пересекает верхнюю границу штампа.", True)
        if any(s["bbox"][2] > page.rect.width + 1 or s["bbox"][0] < -1 for s in spans):
            audit.issue("СВЕРКА-01", place, "Проверьте обрезку текста за краем листа.", True)
    little = Counter()
    for b in blocks:
        if b.get("volume"):
            continue
        sample = flat(b["text"])
        if b.get("level") and audit.req["gost"] and b["level"] <= 3:
            hits = page.search_for(b["text"]) or page.search_for(b["text"].upper())
            found = [
                s
                for s in body
                if any(pdf.Rect(s["bbox"]).intersects(r) for r in hits)
                and flat(s["text"]) in sample
            ]
            if not found and sample:
                found = [s for s in body if sample in flat(s["text"])]
            if not found or any(
                not s["flags"] & 16 and "bold" not in s["font"].lower() for s in found
            ):
                audit.issue(
                    "ШРИФТ-01",
                    place,
                    "Не подтверждено полужирное начертание заголовка «" + b["text"][:75] + "».",
                    True,
                )
        if b["editable"] and (
            len(sample) < 5 and re.search(r"\d", sample) or re.search("[²³]", sample)
        ):
            little[sample] += 1
    for value, n in little.items():
        if text.count(value) < n:
            audit.issue(
                "СВЕРКА-01",
                place,
                "Не подтверждены все вхождения «" + value[:65] + "» в теле страницы.",
                True,
            )
    # Совпадение базовых линий у разных фрагментов может означать наложение.
    lines = {}
    for s in body:
        key = tuple(round(x) for x in s["origin"])
        if key in lines and lines[key] != s["text"] and len(s["text"]) > 2:
            audit.issue(
                "СВЕРКА-01", place, "Проверьте наложение строк рядом с «" + s["text"][:42] + "»."
            )
            break
        lines[key] = s["text"]
    return text


def verify_objects(doc, result, summary, audit):
    """Не засчитывает логотипы в верхних колонтитулах вместо иллюстраций."""
    expected = len(doc.element.body.xpath(".//w:drawing[.//a:blip]"))
    actual = 0
    body = []
    for page, entry in zip(result, summary):
        if entry["role"] == "drawing":
            actual += int(bool(page.get_image_info() or page.get_cdrawings()))
            continue
        images = page.get_image_info()
        actual += sum(
            not (
                b["bbox"][1] < 10 * PT
                and b["bbox"][2] - b["bbox"][0] > 140 * PT
                and audit.req["brand"]
            )
            for b in images
        )
        body.append(flat(page.get_text()))
    if actual < expected:
        audit.issue(
            "СВЕРКА-01",
            "Рисунки",
            f"В документе {expected}, в печати найдено {actual}. Проверьте способ переноса.",
            True,
        )
    for formula in doc.element.body.xpath(".//m:oMath"):
        symbols = [
            flat(t)
            for t in formula.xpath(".//*[local-name()='t']/text()")
            if re.fullmatch(r"[a-zA-Zа-яА-Я0-9.,]+", t)
        ]
        if symbols and not any(all(s in page for s in symbols) for page in body):
            audit.issue(
                "СВЕРКА-01",
                "Формула",
                "Не подтверждены символы формулы. Сверьте исходник и математические шрифты.",
                True,
            )
    for node in doc.element.body.xpath(".//w:r[w:rPr/w:vertAlign]"):
        index = flat("".join(node.xpath("./w:t/text()")))
        if index and not any(index in pg for pg in body):
            audit.issue("СВЕРКА-01", "Индекс", "Не найден индекс " + index[:36], True)
    return dict(
        pictures=expected,
        printed=actual,
        formulas=len(doc.element.body.xpath(".//m:oMath")),
        tables=len(doc.tables),
    )


def check_registers(result, summary, sections, audit):
    """Вычитывает ведомость и форму 2 из распечатанного PDF отдельно от расчётной карты."""
    if not audit.req["gost"]:
        return
    printed = {}
    volume = []
    for item in summary:
        if item["role"] not in ("register", "toc"):
            continue
        page = result[item["page"] - 1]
        if len(page.get_cdrawings()) > 3000:
            continue
        clip = pdf.Rect(17 * PT, 5 * PT, page.rect.width - 4 * PT, page.rect.height - 46 * PT)
        for t in page.find_tables(clip=clip, strategy="lines_strict").tables:
            if t.col_count not in (3, 4):
                continue
            for values in t.extract():
                code, name, n = (s or "" for s in values[-3:])
                if not code or not re.match(r"\d+\s*л\.", n):
                    continue
                if item["role"] == "register":
                    printed[flat(code)] = (re.findall(r"\d+", name), int(n.split()[0]))
                elif "стр." in name:
                    volume.append((flat(code), int(n.split()[0]), name.split(" · стр.")[0]))
    groups = Counter(flat(s["code"]) for s in summary if s["role"] == "drawing")
    own = any(p["id"] == "reg" for p in sections)
    by_id = {s["unit"]: s for s in reversed(summary)}
    for entry in summary:
        if entry["role"] != "drawing":
            continue
        code = flat(entry["code"])
        found = printed.get(code)
        if found is None:
            entry["registered"] = "не удалось проверить"
            audit.issue("ВЕД-05", entry["source"], "Сверьте запись и обозначение в ведомости.", own)
        else:
            sheets, total = found
            entry["registered"] = ", ".join(sheets) or "—"
            if groups[code] != total or entry["sheetNow"] and entry["sheetNow"] not in sheets:
                audit.issue(
                    "ВЕД-05",
                    entry["source"],
                    "Листы или итог в ведомости расходятся с комплектом.",
                    True,
                )
    if audit.req.get("standard") != "2026":
        return
    docs = {p["id"]: p for p in sections if p["first"] and p["role"] not in ("title", "toc")}
    if not any(s.get("code", "").endswith("-С") and s["role"] == "toc" for s in summary):
        return
    if len(volume) != len(docs):
        audit.issue(
            "ТОМ-02",
            "Содержание тома",
            "Проверьте читаемость строк формы 2 и переносы между листами.",
            True,
        )
        return
    for part, (code, total, name) in zip(docs.values(), volume):
        page = by_id[part["id"]]
        page["volumeEntry"] = name
        if code != flat(page["code"]) or total != part["count"]:
            audit.issue(
                "ВЕД-05",
                page["source"],
                "В форме 2 отличаются обозначение или количество листов.",
                True,
            )
