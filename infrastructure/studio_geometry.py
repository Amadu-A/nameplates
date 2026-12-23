"""Измерения в координатах видимого листа, включая повёрнутые страницы."""

import re

import pymupdf as pdf

PT = 72 / 25.4


def bottom_words(page):
    """Выбирает надписи из физического правого нижнего угла."""
    zone = pdf.Rect(
        page.rect.width - 193 * PT, page.rect.height - 66 * PT, page.rect.width, page.rect.height
    )
    return [
        (pdf.Rect(w[:4]) * page.rotation_matrix, w[4])
        for w in page.get_text("words", clip=zone * page.derotation_matrix)
    ]


def read_stamp(page, paths=None):
    """Ищет графу 7 справа от зоны изменений. Цифры вне графы не участвуют."""
    w, h = page.rect.width, page.rect.height
    words = bottom_words(page)
    anchors = [r for r, t in words if t.strip(".:").casefold() == "лист" and r.x0 > w - 53 * PT]
    data = dict(found=False, count=len(anchors), number=None, total=None, box=[], code="")
    if not anchors:
        return data
    a = max(anchors, key=lambda r: r.x0)
    x = (a.x0 + a.x1) / 2
    labels = sum(
        t.lower().strip(".:") in ("листов", "стадия", "изм", "дата", "подп", "лист")
        for _, t in words
    )
    if paths is None:
        paths = page.get_cdrawings()
    # Штамп должен иметь горизонтальную и вертикальную границы в зоне надписи.
    horiz = vert = 0
    for d in paths:
        if "rect" not in d:
            continue
        r = pdf.Rect(d["rect"]) * page.rotation_matrix
        if r.y1 < h - 65 * PT or r.x1 < w - 190 * PT:
            continue
        horiz += r.width > 9 * PT and r.height < PT
        vert += r.height > 4 * PT and r.width < PT
        if r.width > 7 * PT and r.height > 3 * PT and any(el[0] == "re" for el in d["items"]):
            vert += 1
            horiz += 1
        if vert and horiz:
            break
    data["found"] = bool(labels >= 2 and (horiz or vert) or vert and horiz)

    def value(r):
        """Возвращает только значение проверяемой графы."""
        center = (r.x0 + r.x1) / 2
        area = pdf.Rect(center - 7 * PT, r.y1 - 1, center + 7 * PT, min(h, r.y1 + 12 * PT))
        nums = [
            t
            for b, t in words
            if area.contains(pdf.Point((b.x0 + b.x1) / 2, (b.y0 + b.y1) / 2)) and t.isdigit()
        ]
        return int(nums[0]) if len(nums) == 1 and len(nums[0]) <= 5 else None

    data["number"] = value(a)
    inline = [
        t
        for r, t in words
        if t.isdigit() and r.x0 > a.x1 and r.x0 < a.x1 + 5 * PT and abs(a.y0 - r.y0) < 2
    ]
    if len(inline) == 1:
        data["number"] = int(inline[0])
    for r, t in words:
        if t.casefold() == "листов" and r.x0 > x:
            data["total"] = value(r)
            inline = [
                t
                for u, t in words
                if t.isdigit() and u.x0 > r.x1 and u.x0 < r.x1 + 5 * PT and abs(r.y0 - u.y0) < 2
            ]
            if len(inline) == 1:
                data["total"] = int(inline[0])
        if r.x0 > w - 128 * PT and re.fullmatch(r"(?=.*\d)[\w./]+(?:-[\w./]+)+", t) and len(t) > 5:
            data["code"] = t
    data["box"] = [round(i, 2) for i in [x - 7 * PT, a.y0, x + 7 * PT, min(h, a.y1 + 12 * PT)]]
    return data


def regions(page, paths, tables, notes):
    """Объединяет контуры с текстовыми метками. Сетку таблиц восстанавливаем отдельно."""
    boxes = []
    if len(paths) > 4000:
        notes.append("Потеря сложной графики возможна. Выберите графический лист вместо ТЧ.")
        return []
    for path in paths:
        r = path["rect"]
        if max(r.width, r.height) < 2:
            continue
        grid = all(
            item[0] == "re"
            or item[0] == "l"
            and (abs(item[1].x - item[2].x) < 0.5 or abs(item[1].y - item[2].y) < 0.5)
            for item in path["items"]
        )
        if grid and any((pdf.Rect(t.bbox) + (-2, -2, 2, 2)).contains(r) for t in tables):
            continue
        if (
            grid
            and (r.width > page.rect.width * 0.78 or r.height > page.rect.height * 0.8)
            and min(r.width, r.height) < 3
            and (
                r.x1 < 24 * PT
                or r.y1 < 12 * PT
                or r.x0 > page.rect.width - 12 * PT
                or r.y0 > page.rect.height - 12 * PT
            )
        ):
            continue
        if grid and r.width > page.rect.width * 0.8 and r.height > page.rect.height * 0.75:
            continue
        r = r + (-2, -2, 2, 2)
        for other in boxes.copy():
            if other.intersects(r):
                r |= other
                boxes.remove(other)
        boxes.append(r)
    if len(boxes) > 60:
        notes.append("Потеря фрагментов возможна. Выберите графический лист или DOCX.")
        return []
    keep = []
    for box in boxes:
        rect = box & (page.rect * page.derotation_matrix)
        if rect.is_empty:
            continue
        if rect.get_area() > page.rect.get_area() * 0.65 or any(
            rect.intersects(pdf.Rect(t.bbox)) for t in tables
        ):
            notes.append(
                "Потеря редактируемости рисунка или таблицы. Перенесите страницу как графику."
            )
        keep.append(rect)
    return keep
