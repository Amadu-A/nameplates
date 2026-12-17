"""Чтение геометрии, штрихов пунктира и подписей в системе видимого листа."""

import collections
import itertools
import math

import pymupdf as pdf


def box_union(boxes):
    """Объединяет рамки с непустым набором объектов."""
    x, y, z, w = zip(*boxes)
    return [min(x), min(y), max(z), max(w)]


def center(box):
    """Центр видимой области в точках."""
    return (box[0] + box[2]) / 2, (box[1] + box[3]) / 2


def rbox(b):
    """Округляет только координаты в файлах исследования."""
    return [round(x, 2) for x in b]


def wordlist(p):
    """Переводит координаты текста в отображаемые, с учётом поворота PDF."""
    m = p.rotation_matrix
    return [(rbox(pdf.Rect(w[:4]) * m), w[4]) for w in p.get_text("words")]


def family(c):
    """Оттенок как подсказка для выделения трасс без назначения функций линий."""
    if not c or len(c) != 3:
        return "neutral"
    r, g, b = c
    if max(c) - min(c) < 0.19:
        return "neutral"
    if r > b + 0.18 and r > g + 0.18:
        return "red"
    if b > r + 0.18 and b > g + 0.14:
        return "blue"
    if g > r + 0.17 and g > b + 0.14:
        return "green"
    return "other"


def arrow_candidates(paths, p, allow_color=False):
    """Ищет залитые треугольники по опорной стороне и осевой вершине в обоих направлениях."""
    m = p.rotation_matrix
    scale = p.rect.width / 1191
    out = []
    for k, x in enumerate(paths):
        if not (
            "f" in x["type"]
            and (
                max(x.get("fill") or [1]) < 0.22
                or (allow_color and family(x.get("fill")) != "neutral")
            )
        ):
            continue
        rect = pdf.Rect(x["rect"]) * m
        if min(rect.width, rect.height) < 2 * scale or max(rect.width, rect.height) > 28 * scale:
            continue
        pts = {
            tuple(round(q, 1) for q in pdf.Point(v) * m)
            for a in x["items"]
            if a[0] == "l"
            for v in a[1:3]
        }
        if not 3 <= len(pts) <= 7:
            continue
        for j in (0, 1):
            u, v = (rect.width, rect.height) if not j else (rect.height, rect.width)
            if not 0.65 <= u / v < 2.6:
                continue
            bases = collections.Counter(a[j] for a in pts)
            if len(bases) != 2 or min(bases.values()) != 1:
                continue
            tip = next(a for a in pts if bases[a[j]] == 1)
            if abs(tip[1 - j] - center(rect)[1 - j]) > v * 0.10:
                continue
            direction = (
                ("right" if not j else "down")
                if tip[j] == max(bases)
                else ("left" if not j else "up")
            )
            rec = dict(
                box=rbox(rect),
                xy=rbox(center(rect)),
                tip=list(tip),
                direction=direction,
                aspect=round(u / v, 3),
                path_ids=[k],
                path_type=x["type"],
                strokes=len(x["items"]),
            )
            dup = next(
                (
                    q
                    for q in out
                    if q["direction"] == direction and math.dist(q["xy"], rec["xy"]) < 0.55 * scale
                ),
                None,
            )
            if dup:
                dup["path_ids"].append(k)
            else:
                out.append(rec)
            break
    return sorted(out, key=lambda a: (round(a["xy"][1]), a["xy"][0]))


def lines(paths, p, quick=False):
    """Получает отдельные штрихи. CAD-пунктир часто записан серией сплошных линий."""
    m = p.rotation_matrix
    res = []
    scale = p.rect.width / 1191
    for k, x in enumerate(paths):
        if x["type"] != "s":
            continue
        color = x.get("color")
        kind = family(color)
        if quick and kind == "neutral":
            continue
        for a in x["items"]:
            if a[0] != "l":
                continue
            (x1, y1), (x2, y2) = a[1:3]
            if max(abs(x1 - x2), abs(y1 - y2)) < (8 if quick else 1) * scale:
                continue
            if min(abs(x1 - x2), abs(y1 - y2)) > 0.18 * scale:
                continue
            aa, bb = pdf.Point(a[1]) * m, pdf.Point(a[2]) * m
            rect = rbox((min(aa.x, bb.x), min(aa.y, bb.y), max(aa.x, bb.x), max(aa.y, bb.y)))
            length = max(rect[2] - rect[0], rect[3] - rect[1])
            res.append(
                dict(
                    box=rect,
                    length=round(length, 2),
                    axis="h" if abs(aa.y - bb.y) < 0.18 * scale else "v",
                    tint=kind,
                    rgb=[round(c * 255) for c in color] if color else None,
                    width=round(x["width"], 2),
                    path=k,
                )
            )
    return res


def pipe_links(arrows, segs, width):
    """Сопоставляет треугольники с осью соседних линий. Отсекает короткие знаки внутри арматуры."""
    s = width / 1191
    selected = []
    for a in arrows:
        j = int(a["direction"] in ("up", "down"))
        co = a["xy"][j]
        off = a["xy"][1 - j]
        adj = []
        for seg in segs:
            b = seg["box"]
            if seg["axis"] != ("v" if j else "h") or abs(b[1 - j] - off) > 1.25 * s:
                continue
            gap = max(0, b[j] - co, co - b[j + 2])
            if gap < (0.5 * (a["box"][j + 2] - a["box"][j]) + 4 * s) and seg["length"] > 5 * s:
                adj.append(seg)
        adj.sort(key=lambda r: (r["tint"] != "neutral", r["length"]), reverse=True)
        a["axis_support"] = adj[:4]
        if a["aspect"] < 1.04 or a["aspect"] > 1.55 or not adj:
            continue
        if not any(x["length"] >= 9 * s for x in adj):
            continue
        selected.append(a)
    return selected


def dash_bounds(segs, w, h):
    """Проверяет повторяемость штрихов по двум парам противолежащих сторон."""
    s = w / 1191
    groups = collections.defaultdict(list)
    for seg in segs:
        if seg["tint"] != "neutral" or not 11 * s < seg["length"] < 55 * s:
            continue
        j = int(seg["axis"] == "v")
        groups[(j, round(seg["box"][1 - j] / s, 0))].append(seg)
    tracks = [[], []]
    for (j, _), ls in groups.items():
        if len(ls) < 4:
            continue
        ls = sorted(ls, key=lambda r: r["box"][j])
        for ref, num in collections.Counter(round(seg["length"] / s) for seg in ls).most_common(3):
            if num < 3:
                continue
            seq = [seg for seg in ls if abs(seg["length"] / s - ref) < 1.4]
            gaps = [b["box"][j] - a["box"][j + 2] for a, b in zip(seq, seq[1:])]
            regular = sum(0.14 * ref * s < g < 0.95 * ref * s for g in gaps)
            if regular < 2 or regular < 0.62 * len(gaps):
                continue
            box = box_union(seg["box"] for seg in seq)
            if box[j + 2] - box[j] < 0.21 * (h if j else w):
                continue
            tracks[j].append(
                dict(
                    at=box[1 - j],
                    start=box[j],
                    end=box[j + 2],
                    n=len(seq),
                    step=ref,
                    segments=[seg["box"] for seg in seq],
                )
            )
            break
    boxes = []
    if any(len(side) > 32 for side in tracks):
        raise OverflowError
    for h1, h2 in itertools.combinations(sorted(tracks[0], key=lambda k: k["at"]), 2):
        for v1, v2 in itertools.combinations(sorted(tracks[1], key=lambda k: k["at"]), 2):
            x0, y0, x1, y1 = v1["at"], h1["at"], v2["at"], h2["at"]
            sides = [h1, h2, v1, v2]
            if (
                x1 - x0 < 0.24 * w
                or y1 - y0 < 0.2 * h
                or max(seg["step"] for seg in sides) / min(seg["step"] for seg in sides) > 1.23
            ):
                continue
            if not all(
                seg["start"] >= lo - 4 * s
                and seg["end"] <= hi + 4 * s
                and seg["end"] - seg["start"] > 0.43 * (hi - lo)
                for seg, lo, hi in [(h1, x0, x1), (h2, x0, x1), (v1, y0, y1), (v2, y0, y1)]
            ):
                continue
            boxes.append(dict(box=[x0, y0, x1, y1], sides=sides))
    return boxes, tracks


def leaders(paths, p):
    """Ищет наклонные концы выносок от полки Ду, допускает поворот страницы."""
    result = []
    s = p.rect.width / 1191
    m = p.rotation_matrix
    for obj in paths:
        if obj["type"] != "s" or family(obj.get("color")) != "neutral":
            continue
        for a in obj["items"]:
            if a[0] != "l":
                continue
            c, d = pdf.Point(a[1]) * m, pdf.Point(a[2]) * m
            if s <= abs(c.x - d.x) <= 15 * s and 5 * s <= abs(c.y - d.y) <= 36 * s:
                result.append([rbox(c), rbox(d)])
    return result


def geometry(p):
    """Извлекает проверяемые наблюдения до выбора контуров."""
    paths = p.get_cdrawings()
    segs = lines(paths, p)
    ar = arrow_candidates(paths, p)
    sel = pipe_links(ar, segs, p.rect.width)
    bs, tracks = dash_bounds(segs, p.rect.width, p.rect.height)
    return dict(
        width=p.rect.width,
        height=p.rect.height,
        rotation=p.rotation,
        words=wordlist(p),
        all_arrows=ar,
        arrows=sel,
        lines=segs,
        leaders=leaders(paths, p),
        frames=bs,
        tracks=tracks,
        nonempty_dash_styles=sum(x.get("dashes") not in ("[] 0", None, "") for x in paths),
    )
