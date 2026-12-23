"""Сверка реквизитов и версия задания без привязки к формату хранения."""

from collections import defaultdict
from typing import Protocol

from domain.documentation import LABELS, ROLES, DocumentError, clean_date, extract


class Projects(Protocol):
    """Контракт точного поиска по единственному шифру."""

    version: str

    def find(self, code: str) -> dict:
        """Возвращает только атрибуты подтверждённого проекта."""
        ...


def metadata(inputs, projects, profile):
    """Различает подтверждения, конфликты и незаполненные поля."""
    options = defaultdict(dict)
    for unit, text in inputs:
        for key, value in extract(text):
            where = unit["name"] + (f" · стр. {unit['page']}" if unit.get("page") else "")
            if unit["role"] == "drawing" and key in ("code", "section", "volume"):
                continue
            options[key].setdefault(value, where)
    codes = list(options["code"])
    selected = codes[0] if len(codes) == 1 else ""
    lookup = projects.find(selected) if selected else {}
    for key, val in lookup.items():
        if val and key in LABELS:
            options[key][str(val)] = "Справочник " + projects.version
    if profile["organization"]:
        options["org"][profile["organization"]] = "Профиль"
    fields = [
        dict(
            key=k,
            label=label,
            required=k in profile["required"],
            options=options[k],
            value=next(iter(options[k])) if len(options[k]) == 1 else "",
        )
        for k, label in LABELS.items()
    ]
    return dict(
        fields=fields,
        project=selected if lookup else "",
        directory=projects.version,
        gost=any(profile["layers"][u["role"]][0] for u, _ in inputs),
        brand=any(profile["layers"][u["role"]][1] for u, _ in inputs),
        layers=profile["layers"],
    )


def validate_request(meta, req):
    """Проверяет состав и привязку загруженных единиц на сервере."""
    units = {u["id"]: u for u in meta["units"]}
    if sorted(u["id"] for u in req["units"]) != sorted(units):
        raise DocumentError("Изменился состав комплекта. Загрузите файлы снова.")
    values = req["values"]
    if set(values) - set(LABELS):
        raise DocumentError("Неизвестный реквизит")
    for key in ["date", "agreeDate"]:
        if values.get(key):
            if not clean_date(values[key]):
                raise DocumentError("Проверьте даты. Используйте ДД.ММ.ГГ.")
            values[key] = clean_date(values[key])
    if requested_volumes := req.get("volumes", "").strip():
        if any(
            not (3 <= len(line.split("|")) <= 4 and all(s.strip() for s in line.split("|")[:3]))
            for line in requested_volumes.splitlines()
            if line.strip()
        ):
            raise DocumentError(
                "Состав ПД. Укажите номер тома, обозначение и название через вертикальную черту."
            )
    return [dict(units[u["id"]], **u) for u in req["units"]]


def history(previous, requested, meta, author):
    """Отражает каждую подстановку, отмену, правку и изменение порядка."""
    baseline = {field["key"]: field["value"] for field in meta["fields"]}
    base = previous or dict(
        values=baseline,
        edits={},
        units=[{k: u[k] for k in ("id", "role", "sheet", "code")} for u in meta["units"]],
    )
    items = list(base.get("history", []))

    def describe(data, group):
        """Сравнивает отображаемые параметры, независимо от порядка ключей JSON."""
        if group == "profile":
            return {
                k: data.get(k, default)
                for k, default in (
                    ("standard", "2026"),
                    ("objectType", "auto"),
                    ("repairSpec", False),
                    ("volumes", ""),
                    ("baseCode", ""),
                    ("gost", meta.get("gost")),
                    ("brand", meta.get("brand")),
                )
            }
        if group != "units":
            return data[group]
        return {
            u["id"]: " · ".join(
                filter(
                    None,
                    [
                        str(i),
                        ROLES[u["role"]],
                        u.get("code"),
                        u.get("sheet"),
                        u.get("caption"),
                        u.get("change"),
                        u.get("material"),
                        u.get("mass"),
                        u.get("scale"),
                        "Без титула" if u.get("standalone") else "",
                        {
                            "product": "Изделие",
                            "sketch": "Эскиз",
                            "identical": "Одно наименование",
                        }.get(u.get("drawing_kind"), ""),
                        "Сохранить штамп" if u.get("existing_stamp") else "",
                    ],
                )
            )
            for i, u in enumerate(data[group], 1)
        }

    for group in ("values", "edits", "units", "profile"):
        before = describe(base, group)
        after = describe(requested, group)
        for key in sorted(before.keys() | after.keys()):
            old = before.get(key, "")
            new = after.get(key, "")
            if old != new:
                items.append(
                    dict(
                        code=f"РУЧН-{len(items) + 1:02d}",
                        place=LABELS.get(
                            key,
                            {
                                "standard": "Редакция",
                                "objectType": "Тип объекта",
                                "baseCode": "Базовый шифр",
                                "volumes": "Состав ПД",
                                "repairSpec": "Сборка граф",
                                "gost": "Формы ГОСТ",
                                "brand": "Нео-Терм",
                            }.get(key, key),
                        ),
                        before=old,
                        after=new,
                        reason="Правка проектировщика",
                        level="правка",
                        author=author,
                        block=key,
                    )
                )
    return items
