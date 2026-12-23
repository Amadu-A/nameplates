"""Сборка независимых карточек из исходных наблюдений анализаторов."""

import re
from collections import defaultdict

from application.supply import composition
from domain.observations import (
    FLOW_KEYS,
    dimensions,
    edition_name,
    field,
    normalize_mark,
    number,
    observation,
    pair_fields,
    preferred_edition,
)


def split_stamp(stamp):
    """Отделяет позицию перед ТМ, не разрезая диапазон номеров модулей."""
    pair = re.split(r"-(?=(?:ТМ|TM)[\d-]*$)", stamp, maxsplit=1, flags=re.I)
    return pair if len(pair) == 2 else (stamp, "")


def identity(doc):
    """Штамп определяет позицию. Подмодули одной системы различаются по подтверждающим подписям."""
    mark = normalize_mark(doc["mark"]["text"])
    stamp = doc["stamp"]
    pos, part = split_stamp(stamp)
    label = ""
    boundary = []
    if "/ГВС" in mark:
        if any("насосной станции для" in i["text"].lower() for i in doc["clues"]):
            label = "Насосная станция ГВС"
        elif any("ВАП" in i["text"] for i in doc["clues"]):
            label = "ГВС · ВАП"
            boundary = ["Группа ВАП", "Одна ёмкость"]
        else:
            label = part
    elif re.search(r"-ТМ\d", stamp):
        boundary = ["Весь узел", f"Только {part}"]
    key = f"{pos} / {label or mark}"
    return key, mark, label, boundary


def sources(doc, others, mark, label):
    """Привязывает сведения приложений по совпадению маркировки и позиции. ОЛ только для сверки."""
    specs = []
    for aux in others:
        for record in aux.get("catalogue", []):
            if (
                record["kind"] == "product"
                and normalize_mark(record["mark"]) == mark
                and split_stamp(doc["stamp"])[0].split(".")[-1] == record["position"]
            ):
                specs.append((aux, record))
    info = field(
        [
            observation(
                doc,
                "designation",
                doc["mark"],
                mark,
                "Маркировка из штампа РД. Проверьте договорные реквизиты.",
                status="review",
                method="штамп",
            )
        ]
    )
    desc = []
    if label:
        needle = "ВАП" if "ВАП" in label else "насосной станции для"
        for clue in doc["clues"]:
            if needle.lower() in clue["text"].lower():
                desc.append(
                    observation(
                        doc,
                        "description",
                        clue,
                        label,
                        "Назначение подмодуля из РД. Уточните полное наименование.",
                        status="review",
                    )
                )
                break
    for aux, rec in specs:
        desc.append(
            observation(
                aux,
                "description",
                rec,
                rec["description"],
                "Позиция " + rec["position"] + " приложения. Уточните границу поставки.",
                status="context" if label else "review",
                method="таблица ТКП",
            )
        )
    media = [
        observation(
            doc, "coolant", m, m["value"], "Параметры среды в общих данных РД.", method="таблица РД"
        )
        for m in doc["media"]
    ]
    result = dict(designation=info, description=field(desc), coolant=field(media))
    context = defaultdict(list)
    endpoints = {s["preferred"]["endpoint"] for s in doc["schemes"] if s["preferred"]}
    for aux in others:
        if aux.get("withheld"):
            continue
        if aux.get("catalogue") and not any(aux is a for a, _ in specs):
            continue
        for obs in aux.get("facts", []) + aux.get("catalogue", []):
            kind = obs["kind"]
            if kind == "product":
                continue
            if kind == "coolant" and aux["role"] == "ОЛ":
                note = "ОЛ, теплоноситель сети. Убедитесь в принадлежности листа изделию."
                status = "context"
            elif kind in FLOW_KEYS:
                system = obs["system"]
                if (
                    not any(system in ep for ep in endpoints)
                    and not ("/ГВС" in mark and system == "ГВС")
                    and not ("/В." in mark and system in ("ТС", "СВ"))
                ):
                    continue
                note = (
                    "Сведения системы "
                    + system
                    + ". Нужна проверка границы и режима. На ввод автоматически не переносятся."
                )
                status = "context"
            else:
                continue
            if label == "ГВС · ВАП" and kind == "heat_load" and aux["role"] == "ТКП":
                note = "Предварительное ТКП. Нагрузка системы недостоверна для ВАП. Не переносить и не делить между ёмкостями."
            context[kind].append(
                observation(
                    aux,
                    kind,
                    obs,
                    obs["value"] if kind == "coolant" else number(obs["value"]),
                    note,
                    status=status,
                    method=aux["role"],
                )
            )
    backup = context.pop("coolant", [])
    result["coolant"]["options"] += backup
    if not media and backup:
        # Без привязки ОЛ к штампу даже один вариант доступен только по выбору.
        for option in backup:
            option["status"] = "review"
        result["coolant"] = field(backup, choose=False)
    return result, context


def endpoints(doc, scheme, rules):
    """Сохраняет пары и неподписанные варианты отдельно, без переноса соседних величин."""
    page = scheme["page"]
    items = scheme["arrows"]
    pairs = scheme["pairs"].copy()
    if not scheme["preferred"]:
        for a in items:
            for b in items:
                if (
                    a["leg"] != "supply"
                    or b["leg"] != "return"
                    or (a["connection"] and b["connection"])
                ):
                    continue
                if a["line"][1:].partition(".")[2] != b["line"][1:].partition(".")[2]:
                    continue
                pairs.append(
                    dict(
                        supply=a["index"],
                        return_line=b["index"],
                        role="unknown",
                        warnings=["Потеряна подпись подключения"],
                        conflicts=[],
                    )
                )
                if len(pairs) >= 64:
                    break
            if len(pairs) >= 64:
                break
    for pair in pairs:
        a, b = [items[pair[key] - 1] for key in ("supply", "return_line")]
        label = " / ".join((t["connection"] or {}).get("text") or t["line"] for t in (a, b))
        fields = pair_fields(doc, page, a, b, rules)
        for key in FLOW_KEYS:
            if fields[key]["status"] == "auto" and (
                pair != scheme["preferred"]
                or any("Нестандартная" in warning for warning in pair["warnings"])
            ):
                fields[key]["status"] = "review"
        proofs = [
            observation(
                doc,
                "connection",
                dict(
                    text=(t["connection"] or {}).get("text", t["line"]),
                    box=(t["parameters"] or t["connection"] or t["arrow"])["box"],
                ),
                label,
                "Проверьте направление и обозначение линии.",
                page=page,
                role=t["leg"],
                method="вектор",
            )
            for t in (a, b)
        ]
        yield dict(
            label=label,
            page=page,
            lines=[t["line"] for t in (a, b)],
            pipes=[((t["parameters"] or {}).get("pipe") or {}).get("text") for t in (a, b)],
            supply=a["index"],
            back=b["index"],
            fields=fields,
            proofs=proofs,
            preferred=pair == scheme["preferred"],
            warnings=pair["warnings"] + pair["conflicts"],
            role=pair["role"],
        )


def edition(doc, others, rules):
    """Формирует предложения выбранной редакции, сохраняя наблюдения других подключений."""
    node, mark, label, scope = identity(doc)
    doc["node"] = node
    fields, context = sources(doc, others, mark, label)
    fields.update(dimensions(doc))
    flows = [v for s in doc["schemes"] for v in endpoints(doc, s, rules)]
    proposed = [i for i, f in enumerate(flows) if f["preferred"]]
    chosen = proposed[0] if len(proposed) == 1 else None
    if chosen is not None:
        for k, v in flows[chosen]["fields"].items():
            if k == "heat_load" and not v["value"]:
                for f in flows:
                    for alt in f["fields"][k]["options"]:
                        if (
                            label == "Насосная станция ГВС"
                            and f["role"] == "downstream"
                            and f["label"].lower().startswith("подача гвс /")
                            and flows[chosen]["role"] == "inlet_candidate"
                            and alt["role"] == "подача"
                            and alt["unit"] == "Гкал/ч"
                            and alt["status"] != "context"
                            and len(alt["regimes"]) == 1
                            and f["page"] == flows[chosen]["page"]
                        ):
                            related = sorted(
                                {
                                    q["raw"]
                                    for q in context[k]
                                    if q["value"] == alt["value"] and q["unit"] == alt["unit"]
                                }
                            )
                            suggestion = dict(
                                alt,
                                status="review",
                                role="Подача ГВС, выход",
                                reason="Подача ГВС, выход. На вводе Q не указана. Сверьте режим по исходным данным и ТЗ. Связь с ТЗ не подтверждена."
                                + (" Для сверки: " + " / ".join(related) if related else ""),
                            )
                            v["options"].append(suggestion)
                            v["status"] = (
                                "review"
                                if len({x["value"] for x in v["options"]}) == 1
                                else "conflict"
                            )
                            continue
                        context[k].append(
                            dict(
                                alt,
                                status="context",
                                reason="На другой линии · "
                                + f["label"]
                                + ". Принадлежность вводу не установлена.",
                            )
                        )
    for k in FLOW_KEYS:
        fields[k] = field() if chosen is None else dict(flows[chosen]["fields"][k])
        fields[k]["options"] = fields[k]["options"] + context[k]
    for k in ("mass_actual", "climate_rating", "manufacture_date"):
        fields[k] = field()
    for vals in [fields] + [f["fields"] for f in flows]:
        for v in vals.values():
            for opt in v["options"]:
                opt["node"] = node
    return dict(
        id=doc["id"],
        revision=doc["revision"],
        stamp=doc["stamp"],
        version=doc["version"],
        unknown=doc["unknown"],
        withheld=doc["withheld"],
        scope=scope,
        groupOnly=label == "ГВС · ВАП",
        fields=fields,
        flows=flows,
        chosen=chosen,
    )


def assemble(docs, rules):
    """Разделяет изделия и версии. Порядок загрузки не меняет содержание карточек."""
    nodes = {}
    for d in docs:
        d["revision"] = edition_name(d)
    aux = [d for d in docs if d["role"] in ("ОЛ", "ТКП") and not d.get("withheld")]
    for doc in sorted(docs, key=lambda d: d["id"]):
        if doc["role"] != "РД":
            continue
        key, mark, label, scope = identity(doc)
        node = nodes.setdefault(
            key, dict(id=key, title=" · ".join(filter(None, [label, mark])), editions=[])
        )
        node["editions"].append(edition(doc, aux, rules))
    for node in nodes.values():
        versions = node["editions"]
        versions.sort(key=lambda v: (v["withheld"], -v["version"], v["stamp"]))
        node["selected"] = preferred_edition(versions)
    return dict(
        nodes=sorted(nodes.values(), key=lambda n: n["title"]),
        documents=docs,
        algorithm="22.3",
        positions=composition(docs),
        reference=rules["version"],
    )
