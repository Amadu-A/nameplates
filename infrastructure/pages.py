"""Ранжирование страниц по содержимому листов."""

import re

from infrastructure.drawing import arrow_candidates, center, lines, pipe_links


def features(wds, w, h):
    """Дешёвые признаки, включая положение заголовка, штампа и повторных блоков."""
    t = " ".join(t.lower() for b, t in wds)
    heads = [(b, v) for b, v in wds if "принципиаль" in v.lower()]
    title = "схем" in t and any(b[1] < 0.17 * h for b, v in heads)
    stamp = "схем" in t and any(b[0] > 0.53 * w and b[1] > 0.77 * h for b, v in heads)
    markers = {
        "Q": r"\bq\s*(?:от\.|м\.от\.|макс|ср)?\s*=",
        "G": r"\bg\s*(?:от\.|м\.от\.)?\s*=",
        "T": r"[тt]\d[\d.]*\s*(?:от\.|м\.от\.)?\s*=",
        "P": r"[pр]\d*[\d.]*\s*(?:от\.|м\.от\.)?\s*=",
        "DN": r"(?:ду|dn)\s*\d+",
        "OD": r"[ø⌀∅д]\s*\d+\s*[xх×]\s*\d+",
        "heat": r"гкал\s*/\s*ч",
        "flow": r"(?:м[³3]|т)\s*/\s*ч",
        "temperature": r"°\s*[сc]",
        "pressure": "мпа",
    }
    counts = {k: len(re.findall(v, t)) for k, v in markers.items()}
    near = []
    for b, a in wds:
        if re.match(r"^(?:[qQgG]=|[∅Ø⌀]\d+)", a):
            near.append(center(b))
    stacked = sum(
        any(abs(x - X) < 0.045 * w and 0.003 * h < abs(y - Y) < 0.08 * h for X, Y in near)
        for x, y in near
    )
    return dict(
        title=title,
        stamp=stamp,
        mention="схем" in t,
        register=bool(re.search(r"ведомост|перечень|наименование листа|содержание тома", t)),
        markers=counts,
        repeated=stacked,
        words=len(wds),
    )


def is_scheme(p, words):
    """На малотекстовых и спорных листах проверяет графические признаки отдельно."""
    w, h = p.rect.width, p.rect.height
    rec = features(words, w, h)
    score = (
        2 * rec["title"]
        + 2 * rec["stamp"]
        + min(3, sum(bool(n) for n in rec["markers"].values()) * 0.42)
        + min(2, rec["repeated"] * 0.32)
        - 2 * rec["register"]
    )
    if score >= 5.5 or (rec["title"] and rec["stamp"] and not rec["register"]):
        return "текст"
    if len(words) < 20:
        return "растр" if color_runs(p) else None
    if score >= 3:
        paths = p.get_cdrawings()
        segs = lines(paths, p, True)
        count = len(pipe_links(arrow_candidates(paths, p), segs, w))
        both = min(
            sum(a["length"] for a in segs if a["tint"] == c and a["length"] > 0.039 * w) / w
            for c in ("red", "blue")
        )
        if score + min(3, both * 3) + min(2, count * 0.8) >= 5.5:
            return "векторы"
    return None


def color_runs(p):
    """Проверяет только наличие схемы без автоматического чтения растровых значений."""
    import cv2 as cv
    import numpy as np
    import pymupdf as pdf

    cv.setNumThreads(1)
    scale = 1700 / max(p.rect.width, p.rect.height)
    pix = p.get_pixmap(matrix=pdf.Matrix(scale, scale), colorspace=pdf.csRGB, alpha=False)
    hsv = cv.cvtColor(
        np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, 3), cv.COLOR_RGB2HSV
    )
    red = cv.inRange(hsv, (0, 15, 80), (11, 255, 255)) | cv.inRange(
        hsv, (172, 15, 80), (180, 255, 255)
    )
    for mask in [red, cv.inRange(hsv, (90, 15, 80), (134, 255, 255))]:
        n = 0
        for direction in [(40, 1), (1, 40)]:
            opened = cv.morphologyEx(
                mask, cv.MORPH_OPEN, cv.getStructuringElement(cv.MORPH_RECT, direction)
            )
            for c in cv.findContours(opened, cv.RETR_LIST, cv.CHAIN_APPROX_SIMPLE)[0]:
                x, y, w, h = cv.boundingRect(c)
                n += min(w, h) < 5 and max(w, h) > 15 * min(w, h)
        if n < 8:
            return False
    return True
