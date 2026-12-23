"""Наблюдения размеров по видам. Подтверждение базы и принадлежности раме остаётся за ПТО."""

import math
import re

from infrastructure.drawing import box_union, center, lines


def span_for(box, vertical, segments, s):
    """Ищет размерную линию, проходящую под подписью, включая разрывы текстом."""
    j = int(vertical)
    along = center(box)[j]
    cross = center(box)[1 - j]
    eligible = []
    for seg in segments:
        if (seg["axis"] == "v") != vertical or seg["tint"] != "neutral":
            continue
        b = seg["box"]
        dist = abs(b[1 - j] - cross)
        if (
            dist > 13 * s
            or seg["length"] < 24 * s
            or not b[j] - 12 * s <= along <= b[j + 2] + 12 * s
        ):
            continue
        eligible.append((dist, b))
    return min(eligible)[1] if eligible else None


def extension_lines(item, segments, scale):
    """Ищет перпендикулярные выносные штрихи на обоих концах размера в координатах вида."""
    j = int(item["vertical"])
    line = item["line"]
    ends = []
    for end in (line[j], line[2 + j]):
        linked = []
        for seg in segments:
            b = seg["box"]
            if seg["tint"] != "neutral" or (seg["axis"] == "v") == item["vertical"]:
                continue
            if abs(end - b[j]) > 5 * scale or seg["length"] < 5 * scale:
                continue
            if b[1 - j] - 3 * scale <= line[1 - j] <= b[3 - j] + 3 * scale:
                linked.append((abs(end - b[j]), -seg["length"], b))
        ends.append(min(linked)[2] if linked else None)
    return ends


def measure_views(p, words):
    """Относит линии к проекциям по их заголовкам, не сортирует размеры по величине."""
    titles = {}
    s = p.rect.width / 1191
    for b, t in words:
        if t.lower() != "вид" or b[1] > p.rect.height * 0.8:
            continue
        tail = [
            (bb[0], q.strip(".,").lower())
            for bb, q in words
            if 0 <= bb[0] - b[2] < 10 * s and abs(bb[1] - b[1]) < 4 * s
        ]
        if tail:
            key = min(tail)[1]
            if key in ("спереди", "а", "б"):
                if key == "б" and key in titles and center(b)[1] > titles[key][1] + 50 * s:
                    key = "а"
                titles.setdefault(key, center(b))
    if len(titles) < 3:
        return {}
    front = titles["спереди"]
    side = titles["б"]
    plan = titles["а"]
    if plan[1] <= max(front[1], side[1]):
        return {}
    cut = (front[0] + side[0]) / 2
    segs = lines(p.get_cdrawings(), p)
    entries = []
    levels = []
    for b, t in words:
        x, y = center(b)
        if re.fullmatch(r"(?:[+-]\d+|[±]?0)[.,]\d{3}", t) and y <= plan[1] + 24 * s:
            levels.append((b, t.replace("±", "")))
        if not re.fullmatch(r"\d{3,5}\*?", t) or y < min(front[1], side[1]):
            continue
        vertical = b[3] - b[1] > b[2] - b[0]
        on_side = (x - cut) * (side[0] - front[0]) > 0
        if y > plan[1] - 5 * s:
            if on_side:
                continue
            axis = "width" if vertical or y - plan[1] < 26 * s else "length"
            view = "А"
        elif vertical:
            axis = "height"
            view = "Б" if on_side else "спереди"
        else:
            axis = "width" if on_side else "length"
            view = "Б" if on_side else "спереди"
        line = span_for(b, vertical, segs, s)
        entries.append(
            dict(
                axis=axis,
                view=view,
                box=b,
                text=t,
                raw_unit="мм",
                value=int(t.rstrip("*")),
                line=line,
                vertical=vertical,
                y=y,
            )
        )
    results = {k: [] for k in ["length", "width", "height"]}
    for item in entries:
        axis = item["axis"]
        if item["view"] == "А" and (axis == "length" or item["y"] < plan[1] + 4 * s):
            continue
        if not item["line"]:
            continue
        if not item["vertical"] and item["view"] != "А":
            siblings = [
                q for q in entries if q["view"] == item["view"] and not q["vertical"] and q["line"]
            ]
            if any(q["y"] > item["y"] + 7 * s for q in siblings):
                continue
        # На плане внутренние звенья одной цепочки размеров не задают габарит.
        if item["view"] == "А" and item["vertical"]:
            x, top, _, bottom = item["line"]
            if any(
                other is not item
                and other["view"] == "А"
                and other["vertical"]
                and other["line"]
                and abs(other["line"][0] - x) < 28 * s
                and other["line"][1] <= top
                and other["line"][3] >= bottom
                and other["line"][3] - other["line"][1] > bottom - top + 10 * s
                for other in entries
            ):
                continue
        results[axis].append(item)
    for axis, items in results.items():
        for item in items:
            item["extensions"] = extension_lines(item, segs, s)
            item["projections"] = sorted(
                {other["view"] for other in items if other["value"] == item["value"]}
            )
            item["rounded"] = math.ceil(item["value"] / 100) * 100
            item["reason"] = (
                f"Вид {item['view']}. Проверьте концы размерной линии по раме, без опор и арматуры."
            )
            item["priority"] = item["view"] == dict(length="спереди", width="Б", height="Б")[axis]
    if not results["height"]:
        # Отметки не являются габаритом. Любая разность требует явного выбора двух баз.
        for top, a in levels[:16]:
            # Не выдавать промежуточную отметку трубы за верх вида.
            if center(top)[1] > min(front[1], side[1]) + 0.28 * (plan[1] - min(front[1], side[1])):
                continue
            for base, b in levels[:16]:
                if center(top)[1] >= center(base)[1] or float(b.replace(",", ".")) > 0.1:
                    continue
                if center(base)[1] < front[1] + 0.7 * (plan[1] - front[1]):
                    continue

                def projection(box):
                    """Край общей проекции у разделителя допустим для обеих баз."""
                    return (center(box)[0] - cut) * (1 if side[0] > front[0] else -1)

                if (
                    projection(top) * projection(base) < 0
                    and min(abs(projection(top)), abs(projection(base))) > 60 * s
                ):
                    continue
                view = "Б" if projection(top) > 0 else "спереди"
                mm = round((float(a.replace(",", ".")) - float(b.replace(",", "."))) * 1000)
                if mm <= 0:
                    continue
                results["height"].append(
                    dict(
                        axis="height",
                        text=a + " − " + b,
                        raw_unit="м",
                        box=box_union([top, base]),
                        marks=[top, base],
                        value=mm,
                        rounded=math.ceil(mm / 100) * 100,
                        priority=False,
                        context=float(b.replace(",", ".")) != 0
                        and any(
                            float(t.replace(",", ".")) == 0
                            and center(pt)[1] > center(base)[1]
                            and abs(center(pt)[0] - center(base)[0]) < 15 * s
                            for pt, t in levels
                        ),
                        reason=f"Вид {view}. {a} − {b} = {mm} мм, вверх до {math.ceil(mm / 100) * 100} мм. Разность отметок. Убедитесь, что обе относятся к границам рамы. Отметка пола сама по себе высоту не задаёт.",
                    )
                )
    return results
