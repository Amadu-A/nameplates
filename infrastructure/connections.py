"""Привязка параметров к линиям, выделение пар и проверка направления по подписям."""

import math
import re

from infrastructure.drawing import box_union, center

number = r"\d+(?:[,.]\d+)?"
tube = re.compile(r"^[Ø∅⌀](" + number + r")[xх×](" + number + r")$", re.I)
parameter = re.compile(
    r"^(Q|G|[ТTВ]\d+(?:\.\d+)*|[PР]\d+(?:\.\d+)*|ΔP)\s*(м\.от\.|от\.)?\s*=\s*("
    + number
    + r")\s*(Гкал/ч|кВт|МВт|[тм][³3]?/ч|°[CС]|МПа|бар)?$",
    re.I,
)
heading = re.compile(r"^(?:из|от|к|в|подача|циркуляция)$", re.I)


def as_text(items):
    """Соединяет слова без замены десятичного разделителя и меток режимов."""
    return " ".join(t for b, t in items)


def proof(items):
    """Сохраняет исходную надпись с координатами её слов."""
    return dict(text=as_text(items), box=box_union(b for b, t in items))


def above(a, b):
    """Проверяет принадлежность одной строке в видимых координатах."""
    return abs(center(a)[1] - center(b)[1]) <= 0.32 * max(a[3] - a[1], b[3] - b[1])


def following(words, b, s):
    """Ищет продолжение данной строки с ограничением на пробел."""
    right = []
    for bb, t in sorted(words, key=lambda z: z[0][0]):
        if bb[0] < b[2] - 1 * s or not above(b, bb):
            continue
        prev = right[-1][0] if right else b
        if bb[0] - prev[2] > 9 * s:
            break
        right.append((bb, t))
    return right


def collect(g):
    """Строит независимые списки обозначений труб, характеристик, Ду и подключений."""
    s = g["width"] / 1191
    words = g["words"]
    heads = []
    dims = []
    tokens = []
    pipes = []
    for b, t in words:
        if m := tube.fullmatch(t):
            pipes.append(dict(**proof([(b, t)]), OD=m[1], wall=m[2], unit="мм"))
        if heading.fullmatch(t):
            tail = following(words, b, s)
            seq = [(b, t)]
            for bb, v in tail:
                if (
                    "=" in v
                    or v.startswith(("∅", "Ду"))
                    or re.fullmatch(r"\d+\.\d+.*|[ТT]\d+,?", v)
                ):
                    break
                seq.append((bb, v))
            if len(seq) > 1:
                rec = proof(seq)
                key = re.sub("[^А-ЯA-Z0-9]", "", as_text(seq[1:]).upper())
                if key.startswith("СИСТЕМ") and "ТЕПЛОПОТРЕБЛЕНИЯ" in key:
                    key = "ТЕПЛОПОТРЕБЛЕНИЕ"
                if "ЦИРКУЛЯЦИИГВС" in key:
                    key = "ГВС"
                toward = t.lower() in ("от", "из", "циркуляция")
                connected = as_text(tail)
                tag = re.search(r"([ТT]\d+(?:\.\d+)*),", connected)
                dn = re.search(r"(?:Ду|DN)\s*(\d+)", connected)
                if tag and dn:
                    rec.update(inline_dn=dn[1], inline_line=tag[1], full=proof([(b, t)] + tail[:7]))
                rec.update(endpoint=key, toward=toward)
                heads.append(rec)
        if re.match(r"^(?:Ду|DN)", t, re.I):
            seq = [(b, t)]
            if len(t) == 2:
                seq += following(words, b, s)[:1]
            if m := re.fullmatch(r"(?:Ду|DN)\s*(\d+)", as_text(seq), re.I):
                dims.append(dict(**proof(seq), value=m[1]))
        if not re.match(r"^(?:Q|G|[ТTВPР]\d|ΔP)", t):
            continue
        tail = following(words, b, s)
        for add in range(min(4, len(tail)), -1, -1):
            seq = [(b, t)] + tail[:add]
            m = parameter.fullmatch(as_text(seq))
            if not m:
                continue
            key, mode, value, unit = m.groups()
            if not unit:
                continue
            f = {"Q": "Q", "G": "G", "Δ": "dP", "Т": "T", "T": "T", "В": "T", "Р": "P", "P": "P"}[
                key[0]
            ]
            if (
                (f == "G" and not re.fullmatch(r"[тм][³3]?/ч", unit, re.I))
                or (f == "Q" and unit.lower() not in ("гкал/ч", "мвт", "квт"))
                or (f == "T" and not unit.startswith("°"))
                or (f in ("P", "dP") and unit.lower() not in ("мпа", "бар"))
            ):
                continue
            tokens.append(
                dict(
                    **proof(seq),
                    kind=f,
                    line=key if f in ("T", "P") else None,
                    regime=mode,
                    value=value,
                    unit=unit,
                )
            )
            break
    return pipes, tokens, heads, dims


def blocks(pipes, tokens, s):
    """Объединяет соседние строки в колонку по оси подписи OD, учитывая однострочные пары."""
    results = []
    for pipe in pipes:
        x, y = pipe["box"][:2]
        column = [t for t in tokens if abs(t["box"][0] - x) < 6 * s]
        chosen = []
        for sign in (-1, 1):
            at = y
            for t in sorted(
                (q for q in column if (q["box"][1] - y) * sign > 0),
                key=lambda q: abs(q["box"][1] - y),
            ):
                if abs(t["box"][1] - at) > 19 * s:
                    break
                at = t["box"][1]
                chosen.append(t)
        if not any(t["kind"] == "T" for t in chosen):
            beside = [
                t
                for t in tokens
                if t["kind"] == "T"
                and abs(t["box"][1] - y) < 14 * s
                and -52 * s < t["box"][0] - x < 6 * s
            ]
            if beside:
                chosen.append(min(beside, key=lambda t: math.dist(t["box"][:2], (x, y))))
        chosen.sort(key=lambda t: t["box"][1])
        results.append(
            dict(
                box=box_union([pipe["box"]] + [q["box"] for q in chosen]),
                pipe=pipe,
                **{k: [q for q in chosen if q["kind"] == k] for k in ("Q", "G", "T", "P", "dP")},
            )
        )
    return results


def assign(items, arrows, limit, score):
    """Взаимно однозначные локальные привязки, без переноса отсутствующего фрагмента с соседней ветви."""
    ranked = sorted((score(a, b), i, j) for i, a in enumerate(arrows) for j, b in enumerate(items))
    use = {}
    used = set()
    for distance, i, j in ranked:
        if distance > limit or j in used or i in use:
            continue
        use[i] = j
        used.add(j)
    return use


def boundary(a, frames, s):
    """Отделяет контакт с реальным штрихом от контакта с восстановленным контуром и простого сближения."""
    if len(frames) != 1 or a["direction"] not in ("left", "right"):
        return dict(status="нет рамки")
    frame = frames[0]
    x, y = a["xy"]
    x0, y0, x1, y1 = frame["box"]
    if not y0 <= y <= y1:
        return dict(status="вне")
    near = min((x0, x1), key=lambda u: abs(u - x))
    left = near == x0
    sides = frame["sides"][2 if left else 3]["segments"]
    brush = any(b[1] - 0.25 * s <= y <= b[3] + 0.25 * s for b in sides)
    seg = a["axis_support"][0]["box"]
    length = max(0, seg[0] - near, near - seg[2])
    if min(abs(x - near), length) > 32 * s:
        return dict(status="внутри")
    return dict(
        status=("штрих" if brush else "разрыв пунктира") if length < 1 * s else "возле рамки",
        x=near,
        y=y,
        gap_pt=round(length, 2),
        toward=(a["direction"] == "right") == left,
    )


def local_reach(a, g, s):
    """Вспомогательная проверка направления по протяжённости соосных отрезков с обеих сторон стрелки."""
    x, y = a["xy"]
    runs = [
        q["box"]
        for q in g["lines"]
        if q["axis"] == "h" and abs(q["box"][1] - y) < 0.85 * s and q["length"] > 15 * s
    ]
    if len(runs) < 2 or a["direction"] not in ("right", "left"):
        return None
    neg = max(0, x - min(b[0] for b in runs))
    pos = max(0, max(b[2] for b in runs) - x)
    if max(pos, neg) < 110 * s or max(pos, neg) < 2.5 * min(neg, pos):
        return None
    return dict(
        before_x=round(neg, 2),
        after_x=round(pos, 2),
        toward=(pos > neg) == (a["direction"] == "right"),
    )


def extract(g):
    """Привязывает независимые семантические и графические признаки к внешним и внутренним стрелкам."""
    s = g["width"] / 1191
    pipes, tokens, names, dns = collect(g)
    groups = blocks(pipes, tokens, s)
    arr = g["arrows"]

    def cost(a, b):
        """Считает поперечный отступ до области, включая случаи с подписью под линией."""
        x, y = a["xy"]
        u, v, z, t = b["box"]
        return (
            math.hypot(max(u - x, x - z, 0), 1.25 * max(v - y, y - t, 0))
            + 0.53 * abs(center(b["pipe"]["box"])[1] - y)
            if min(abs(v - y), abs(t - y)) < 50 * s
            else 1e4
        )

    def caption_cost(a, b):
        """Учитывает близость именно строки названия к отрезку."""
        x, y = a["xy"]
        u, v = center(b["box"])
        return math.hypot(x - u, 3 * (y - v)) if abs(y - v) < 16 * s else 1e4

    matching = assign(groups, arr, 91 * s, cost)
    captions = assign(names, arr, 87 * s, caption_cost)
    hits = []
    for idx, a in enumerate(arr):
        group = groups[matching[idx]] if idx in matching else None
        name = names[captions[idx]] if idx in captions else None
        x, y = a["xy"]
        edge = boundary(a, g["frames"], s)
        attached_dn = []
        for dn in dns:
            u, v = center(dn["box"])
            if abs(x - u) < 76 * s and abs(y - v) < 18 * s:
                leaders = []
                for segment in g["leaders"]:
                    for start, end in (segment, segment[::-1]):
                        if (
                            abs(start[0] - dn["box"][2]) < 5 * s
                            and abs(start[1] - dn["box"][3]) < 2.6 * s
                            and abs(end[1] - y) < 1.2 * s
                        ):
                            leaders.append([start, end])
                attached_dn.append(
                    dict(**dn, dist_pt=round(math.hypot(x - u, y - v), 2), leaders=leaders)
                )
        attached_dn.sort(key=lambda z: (not z["leaders"], z["dist_pt"]))
        dn = None
        if name and "inline_dn" in name:
            dn = dict(value=name["inline_dn"], basis="надпись", source=name["full"])
        elif (
            len(attached_dn) == 1
            and name
            and abs(attached_dn[0]["box"][0] - name["box"][0]) < 3 * s
            and abs(attached_dn[0]["box"][1] - name["box"][1]) < 16 * s
        ):
            dn = dict(
                value=attached_dn[0]["value"], basis="строка под подписью", source=attached_dn[0]
            )
        elif (
            attached_dn
            and name
            and attached_dn[0]["leaders"]
            and group
            and group["Q"]
            and group["T"]
        ):
            dn = dict(
                value=attached_dn[0]["value"],
                basis="выноска у линии, проверить",
                source=attached_dn[0],
            )
        if (
            not dn
            and group
            and group["Q"]
            and attached_dn
            and name
            and attached_dn[0]["dist_pt"] < 25 * s
            and len(attached_dn) == 1
        ):
            dn = dict(
                value=attached_dn[0]["value"],
                basis="соседняя выноска, проверить",
                source=attached_dn[0],
            )
        tag = group["T"][0]["line"] if group and group["T"] else (name or {}).get("inline_line")
        kind = None
        if tag and tag[0] in "ТT":
            base = tag[1:].split(".")[0]
            kind = "supply" if base in ("1", "3") else "return" if base in ("2", "4") else None
        reach = local_reach(a, g, s)
        issues = []
        if edge.get("toward") is not None and name and edge["toward"] != name["toward"]:
            issues.append("Конфликт направления с рамкой")
        if not group:
            issues.append("Нет собственного блока OD")
        if not name:
            issues.append("Нет соседней подписи подключения")
        if dn and len(attached_dn) > 1:
            issues.append("Близко несколько Ду")
        hits.append(
            dict(
                index=idx + 1,
                arrow=a,
                connection=name,
                parameters=group,
                line=tag,
                leg=kind,
                DN=dn,
                nearby_DN=attached_dn,
                edge=edge,
                reach_check=reach,
                flags=issues,
            )
        )
    pairs = []
    remainder = set(range(1, len(hits) + 1))
    for a in hits:
        name = a["connection"]
        if not name or a["leg"] != "supply":
            continue
        for b in hits:
            back = b["connection"]
            if (
                not back
                or b["leg"] != "return"
                or back["endpoint"] != name["endpoint"]
                or back["toward"] == name["toward"]
            ):
                continue
            candidates = [a, b]
            conflicts = [v for r in candidates for v in r["flags"] if "Конфликт" in v]
            warnings = []
            if name["toward"]:
                for r in candidates:
                    reach = r["reach_check"]
                    if reach and reach["toward"] != r["connection"]["toward"]:
                        conflicts.append("Подпись противоречит стрелке и соосным участкам")
                if not any(r["reach_check"] or "toward" in r["edge"] for r in candidates):
                    conflicts.append("Недостаточно независимых признаков направления")
            tt = [r["line"][1:].split(".") for r in candidates]
            if tt[0][1:] != tt[1][1:] or (tt[0][0], tt[1][0]) not in [("1", "2"), ("3", "4")]:
                warnings.append("Нестандартная пара обозначений")
            for field in ["Q", "G", "OD", "wall"]:
                values = [
                    [tar["value"] for tar in (r["parameters"] or {}).get(field, [])]
                    if field in ["Q", "G"]
                    else ((r["parameters"] or {}).get("pipe") or {}).get(field)
                    for r in candidates
                ]
                if all(values) and values[0] != values[1]:
                    warnings.append("Различается " + field)
            if not (a["parameters"] or {}).get("Q"):
                warnings.append("Нет Q на этой подаче")
            if len((a["parameters"] or {}).get("T", [])) > 1:
                warnings.append("Несколько режимов")
            if a["arrow"]["direction"] == b["arrow"]["direction"]:
                warnings.append("Локальные стрелки сонаправлены, требуется трассировка поворотов")
            if len(pairs) >= 128:
                raise OverflowError
            pairs.append(
                dict(
                    endpoint=name["endpoint"],
                    supply=a["index"],
                    return_line=b["index"],
                    role="inlet_candidate" if name["toward"] else "downstream",
                    warnings=warnings,
                    conflicts=conflicts,
                )
            )
            remainder.difference_update([a["index"], b["index"]])
    proposals = [p for p in pairs if p["role"] == "inlet_candidate" and not p["conflicts"]]
    return dict(
        arrows=hits,
        pairs=pairs,
        unpaired=sorted(remainder),
        preferred=proposals[0] if len(proposals) == 1 else None,
        unassigned_blocks=[gr for j, gr in enumerate(groups) if j not in matching.values()],
        isolated_parameters=[t for t in tokens if not any(t in gr[t["kind"]] for gr in groups)],
        approved=False,
    )
