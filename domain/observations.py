"""Правила выбора черновых значений. Наблюдения не содержат решений пользователя."""

import re
from decimal import Decimal

FLOW_KEYS = ("heat_load", "temp_supply", "temp_return", "pipe", "inlet_dn")
AXES = ("length", "width", "height")
UNITS = {
    "heat_load": "Гкал/ч",
    "temp_supply": "°C",
    "temp_return": "°C",
    "pipe": "мм",
    "inlet_dn": "DN",
    **{a: "мм" for a in AXES},
}


def number(text):
    """Нормализует разделитель без потери точности."""
    return format(Decimal(str(text).replace(",", ".")).normalize(), "f").replace(".", ",")


def observation(
    doc,
    key,
    items,
    value,
    reason,
    *,
    page=None,
    method="текст",
    status="auto",
    role=None,
    unit=None,
):
    """Сохраняет доказательства каждого режима и адрес источника независимо от сводного поля."""
    if not isinstance(items, list):
        items = [items]
    first = items[0]
    page = page or first.get("page")
    sheet = doc["pages"][page - 1]["sheet"] if page else None
    return dict(
        field=key,
        node=doc.get("node"),
        doc=doc["id"],
        revision=doc["revision"],
        page=page,
        sheet=sheet,
        paragraph=first.get("paragraph"),
        boxes=[i["box"] for i in items if i.get("box")],
        raw=" · ".join(i["text"] for i in items),
        value=str(value),
        method=method,
        reason=reason,
        unit=unit if unit is not None else UNITS.get(key, ""),
        raw_unit=first.get("raw_unit", first.get("unit", unit or UNITS.get(key, ""))),
        line=first.get("line"),
        role=role,
        regimes=[i.get("regime") for i in items],
        status=status,
    )


def field(options=(), *, choose=True):
    """Автоматически выбирает только согласованные применимые значения одного приоритета."""
    options = list(options)
    candidates = [q for q in options if q["status"] != "context"]
    active = (
        candidates[0]
        if candidates and choose and len({q["value"] for q in candidates}) == 1
        else None
    )
    return dict(
        value=active["value"] if active else "",
        status=active["status"] if active else "conflict" if candidates else "missing",
        source=active,
        options=options,
    )


def diameters(doc, page, line, rules):
    """Сверяет выноску подачи со справочником только при точном соответствии."""
    out = []
    pipe = (line.get("parameters") or {}).get("pipe")
    if explicit := line.get("DN"):
        check = bool(len(line.get("nearby_DN", [])) > 1 or "соседняя" in explicit["basis"])
        out.append(
            observation(
                doc,
                "inlet_dn",
                explicit["source"],
                explicit["value"],
                "Ду подачи · " + explicit["basis"],
                page=page,
                role="подача",
                method="выноска",
                status="context"
                if "соседняя" in explicit["basis"]
                else "review"
                if check
                else "auto",
            )
        )
    for item in line.get("callouts", []):
        out.append(
            observation(
                doc,
                "inlet_dn",
                item,
                item["dn"],
                "Выноска РД · " + item["text"] + " · " + line["line"],
                page=item["page"],
                role="подача",
                method="выноска",
                status="context" if item.get("weak") else "auto",
            )
        )
    direct = [v for v in out if v["status"] != "context"]
    if pipe:
        for rule in rules["rules"]:
            if number(rule["od"]) != number(pipe["OD"]) or (
                rule["wall"] is not None
                and (not pipe.get("wall") or number(rule["wall"]) != number(pipe["wall"]))
            ):
                continue
            if (
                rule.get("standards")
                and pipe.get("standard")
                and str(pipe["standard"]) not in rule["standards"]
            ):
                continue
            confirmed = rule["type"] == "confirmed"
            note = (
                "Предложение по примечанию сводной таблицы. Требуется проверка ПТО."
                if rule["type"] == "proposal"
                else "Подтверждена пара диаметра и стенки."
                if confirmed
                else "Справочное соответствие наружному диаметру. Сверьте сортамент."
            )
            out.append(
                observation(
                    doc,
                    "inlet_dn",
                    pipe,
                    rule["dn"],
                    f"{note} {rule['source']}, версия {rules['version']}.",
                    page=page,
                    role="подача",
                    method="справочник",
                    status="auto" if confirmed else "review",
                )
            )
    if not out and pipe:
        out.append(
            observation(
                doc,
                "inlet_dn",
                pipe,
                "",
                "Нет прямого Ду и точного соответствия. Уточните по проекту.",
                page=page,
                method="справочник",
                role="подача",
                status="context",
            )
        )
    direct.sort(key=lambda item: item["status"] != "auto")
    if direct:
        if any(o["method"] == "справочник" and o["value"] != direct[0]["value"] for o in out):
            for item in direct:
                item.update(
                    status="review",
                    reason=item["reason"] + ". Расхождение со справочником. Сверьте Ду.",
                )
            for item in out:
                if item["method"] == "справочник":
                    item["status"] = "context"
        return dict(field(direct), options=out)
    resolution = field(out)
    if not resolution["value"] and out and all(o["status"] == "context" for o in out):
        resolution.update(status="review")
    return resolution


def modes_for(doc, page, supply, back):
    """Соединяет три столбца по ключу режима, включая источник каждой цифры."""
    order = {"от.": "Отопительный", "м.от.": "Межотопительный"}
    groups = {m: dict(id=m, label=name, items={}, sources={}) for m, name in order.items()}
    for key, flow, col in (
        ("heat_load", supply, "Q"),
        ("temp_supply", supply, "T"),
        ("temp_return", back, "T"),
    ):
        values = (flow.get("parameters") or {}).get(col, [])
        if len(values) != 2 or len({v["unit"] for v in values}) != 1:
            return []
        for v in values:
            mode = (v.get("regime") or "").lower()
            if mode not in groups or key in groups[mode]["items"]:
                return []
            groups[mode]["items"][key] = v
            groups[mode]["sources"][key] = observation(
                doc,
                key,
                v,
                number(v["value"]),
                order[mode],
                page=page,
                unit=v["unit"],
                method="режим РД",
            )
    return list(groups.values())


def pair_fields(doc, page, supply, back, rules):
    """Связывает две линии. Возврат, ответвления и групповая нагрузка разделены."""
    result = {}
    schedules = modes_for(doc, page, supply, back)
    for key, side, kind in [
        ("heat_load", supply, "Q"),
        ("temp_supply", supply, "T"),
        ("temp_return", back, "T"),
    ]:
        side_role = "подача" if side is supply else "обратка"
        items = (side.get("parameters") or {}).get(kind, [])
        result[key] = field()
        if not items:
            continue
        if schedules:
            items = [m["items"][key] for m in schedules]
        elif any(
            len((flow.get("parameters") or {}).get(param, [])) > 1
            for flow, param in [(supply, "Q"), (supply, "T"), (back, "T")]
        ):
            result[key] = field(
                [
                    observation(
                        doc,
                        key,
                        q,
                        number(q["value"]),
                        "Режимы не сопоставлены. Выберите значение после сверки.",
                        page=page,
                        role=side_role,
                        status="review",
                        unit=q["unit"],
                    )
                    for q in items
                ],
                choose=False,
            )
            continue
        units = {q["unit"] for q in items}
        modes = [q["regime"] for q in items]
        if len(units) != 1 or len(set(modes)) != len(modes):
            result[key] = field(
                [
                    observation(
                        doc,
                        key,
                        q,
                        number(q["value"]),
                        "Разные единицы или записи одного режима.",
                        page=page,
                        role=side_role,
                        status="review",
                        unit=q["unit"],
                    )
                    for q in items
                ],
                choose=False,
            )
            continue
        multi = key == "heat_load" and len(items) > 1
        status = "review" if multi else "auto"
        reason = (
            "Проверьте соответствие нагрузок режимам работы."
            if multi
            else "Надпись на линии подключения."
        )
        unit = items[0]["unit"] if key == "heat_load" else "°C"
        result[key] = field(
            [
                observation(
                    doc,
                    key,
                    items,
                    ":".join(number(q["value"]) for q in items),
                    reason,
                    page=page,
                    method="вектор и подпись",
                    role=side_role,
                    status=status,
                    unit=unit,
                )
            ]
        )
    if schedules:
        for sched in schedules:
            sched.pop("items")
        for key in ("heat_load", "temp_supply", "temp_return"):
            result[key]["modes"] = schedules
    heat = result["heat_load"]
    returned = (back.get("parameters") or {}).get("Q", [])
    if schedules and returned:
        returned = sorted(returned, key=lambda r: r["regime"] != "от.")
    if returned and heat["source"]:
        units = {q["unit"] for q in returned}
        baseline = heat["source"]
        if len(units) == 1 and baseline["unit"] in units:
            modes = [q["regime"] for q in returned]
            if modes == baseline["regimes"]:
                value = ":".join(number(q["value"]) for q in returned)
                if value != baseline["value"]:
                    alternative = observation(
                        doc,
                        "heat_load",
                        returned,
                        value,
                        "Нагрузка возврата отличается. Сверьте обе подписи.",
                        page=page,
                        role="обратка",
                        unit=returned[0]["unit"],
                        status="review",
                    )
                    result["heat_load"] = field([baseline, alternative])
    hot, cold = result["temp_supply"]["source"], result["temp_return"]["source"]
    if hot and cold and hot["regimes"] != cold["regimes"]:
        for key in ["temp_supply", "temp_return"]:
            result[key] = field(result[key]["options"], choose=False)
    if (pipe := (supply.get("parameters") or {}).get("pipe")) and pipe.get("wall"):
        result["pipe"] = field(
            [
                observation(
                    doc,
                    "pipe",
                    pipe,
                    number(pipe["OD"]) + "×" + number(pipe["wall"]),
                    "Наружный диаметр и стенка подающей линии.",
                    page=page,
                    method="обозначение трубы",
                    role="подача",
                )
            ]
        )
    else:
        result["pipe"] = field()
    result["inlet_dn"] = diameters(doc, page, supply, rules)
    return result


def dimensions(doc):
    """При конкурирующих размерных линиях и высотных отметках ожидает выбора инженера."""
    result = {}
    for key in AXES:
        items = [q for q in doc["dimensions"] if q["axis"] == key]
        options = []
        for q in items:
            ev = observation(
                doc,
                key,
                q,
                q["rounded"],
                q["reason"] + f" До округления {q['value']} мм.",
                status="review",
                method="отметки" if q.get("marks") else "размерная линия",
            )
            ev.update(
                before_rounding=q["value"],
                dimension_line=q.get("line"),
                marks=q.get("marks"),
                extensions=q.get("extensions"),
                projections=q.get("projections"),
                view=q.get("view"),
            )
            if q.get("context"):
                ev.update(status="context", reason="Промежуточная отметка. " + ev["reason"])
            options.append(ev)
        priority = [v for q, v in zip(items, options) if q["priority"]]
        eligible = priority or [v for v in options if v["dimension_line"]]
        candidates = eligible or [v for v in options if len(v["marks"] or []) == 2]
        candidates = [v for v in candidates if v["status"] != "context"]
        bases = {(v["before_rounding"], v["raw"] if v["marks"] else "") for v in candidates}
        result[key] = field(candidates, choose=len(bases) == 1)
        result[key]["options"] = []
        for v in candidates + options:
            if v not in result[key]["options"]:
                result[key]["options"].append(v)
    return result


def normalize_mark(mark):
    """Отбрасывает пунктуацию конца предложения, сохраняя значимые дроби и суффиксы."""
    return re.sub(r"\s+", " ", mark).strip().rstrip(";,.")


def edition_name(d):
    """Обозначает сомнения в редакции отдельно от номера разрешения."""
    if d.get("withheld"):
        return "Не выдано"
    if d.get("unknown"):
        return "Редакция не установлена"
    if d["role"] != "РД":
        return d["role"]
    return "Изм. " + str(d["version"]) if d["version"] else "Базовая РД"


def preferred_edition(editions):
    """Сравнивает изменения только в рамках одного штампа, включая подтверждение разрешением."""
    available = [v for v in editions if not v["withheld"]]
    if len({v["stamp"] for v in available}) != 1 or any(v["unknown"] for v in available):
        return None
    top = max(v["version"] for v in available)
    leaders = [v for v in available if v["version"] == top]
    return leaders[0]["id"] if len(leaders) == 1 else None
