"""Исполняемые решения профиля. Подлинники нормативов не входят в пакет приложения."""

import re

HANDLERS = {
    "ОСН": "section_styles",
    "ТИТ": "title",
    "ЧИС": "normalize",
    "ТЕК": "process_paragraphs",
    "ТАБ": "process_tables",
    "СНД": "Audit.finish",
    "СОК": "Audit.finish",
    "ВЕД": "register",
}
EXTRA = {
    "ТОМ-02": ("spds", "8.1.5, форма 2", "volume_table"),
    "ПД-13": ("spds", "8.1.6, форма 13", "composition"),
    "ПД-87": ("pp", "3.1, 3.2, 13", "outline"),
    "СПЕЦ-01": ("customer", "форма 1, девять граф по ТЗ", "process_tables"),
    "ШРИФТ-01": ("customer", "полужирные заголовки", "verify_pdf"),
    "ГЧ-02": ("customer", "3.14", "input_doc"),
    "НТ-01": ("brand", "галерея Word", "gallery"),
    "ОГЛ-03": ("customer", "содержание ТЧ", "verify_pdf"),
    "СВЕРКА-01": ("customer", "контроль потерь", "verify_pdf"),
}
REVIEW = set(
    "ОСН-15 ТИТ-07 ВЕД-05 ВЕД-06 ТЕК-05 ТЕК-06 ТЕК-09 ТЕК-11 СНД-01 СНД-04 СНД-06 СОК-02 ТАБ-09 ТАБ-11 ТАБ-13 ЧИС-12 ЧИС-14 ПД-87 ШРИФТ-01 СВЕРКА-01".split()
)
PROPOSE = {"СНД-03", "СПЕЦ-01", "ГЧ-02"}


def registry(config, rules):
    """Привязывает исходные условия к обработчикам и основаниям."""
    result = {}
    for code, condition in {**rules, **{k: v[1] for k, v in EXTRA.items()}}.items():
        block = code.split("-")[0]
        if code in EXTRA:
            source, clause, handler = EXTRA[code]
        else:
            handler = HANDLERS[block]
            source, clause = {
                "ОСН": ("spds", "5.2, Е, Ж"),
                "ТИТ": ("spds", "8.1.4, форма 12"),
                "ЧИС": ("eskd", "5.2, в т.ч. 5.2.4"),
            }.get(block, ("customer", code))
        form = block in ("ОСН", "ТИТ", "ВЕД")
        if code in ("ОСН-06", "ОСН-07"):
            condition = (
                "Выбор по матрице СПДС 5.2.2–5.2.3. Прежнее условие для сравнения — " + condition
            )
        if block == "ЧИС" and code != "ЧИС-05":
            source, clause = "customer", code
        if code == "ТИТ-04":
            source, clause = "customer", code
        if code == "ВЕД-05":
            handler = "verify_mark"
        if code == "ОСН-15":
            handler = "assemble"
        if code == "СНД-02":
            handler = "process_paragraphs"
        if code in ("СНД-03", "ТЕК-05", "ТЕК-06", "ТЕК-09", "ТЕК-11", "ВЕД-06", "ЧИС-14"):
            handler = "Audit.findings"
        if code == "СНД-05":
            handler = "normalize"
        if code == "СОК-01" or code in ("ТАБ-01", "ТАБ-02"):
            handler = "process_paragraphs"
        if code == "ЧИС-12":
            handler = "Audit.finish"
        params = {
            "ОСН": config["frame"],
            "ТЕК": {"indent": 12.5, "spacing": [12, 6]},
            "ТАБ": {"body": 10, "repeatHeader": True},
            "ТИТ": {"kind": 15},
            "ВЕД": {"group": "code"},
            "ЧИС": {"decimal": ",", "precision": "исходная"},
        }
        if code in ("ОСН-06", "ОСН-07"):
            params["ОСН"] = config["forms"]
        result[code] = dict(
            id=code,
            protocol=code,
            source=source,
            edition=config["editions"][source],
            clause=clause,
            block=block,
            condition=condition,
            exceptions="Исходный неотделимый штамп, выключенные формы"
            if form
            else "Защищённые фрагменты, неподтверждённое значение, неактивный слой",
            parameters=params.get(block, {"policy": code}),
            unit={"ОСН": "мм", "ТЕК": "мм, пт", "ТАБ": "пт", "ТИТ": "пт", "ВЕД": "лист"}.get(
                block, "по контексту"
            ),
            action="только выявляет"
            if code in REVIEW
            else "предлагает исправление"
            if code in PROPOSE
            else "исправляет автоматически",
            handler=handler,
            severity="блокировка при потере или неполноте формы"
            if form or code in ("СПЕЦ-01", "СВЕРКА-01", "ШРИФТ-01")
            else "проверка",
            tests="test_iteration.py"
            if code in EXTRA
            else "test_automatic.py"
            if code not in REVIEW | PROPOSE
            else "test_studio_rules.py::" + ("test_forms" if form else "test_body_rules"),
        )
    return result


def choose_form(config, part, first, with_title):
    """Выбирает сетку по роли, наличию титула и положению листа."""
    role = part["role"]
    kind = (
        part.get("drawing_kind", "drawing")
        if role == "drawing"
        else role
        if role in ("volume", "composition")
        else "text"
        if with_title
        else "standalone"
    )
    return config["forms"][kind][0 if first else 1]


def outline(config, kind, values, headings):
    """Результат сверки оглавления не подтверждает наличие инженерного обоснования."""
    if not re.search("проектн|^ПД$|^П$", values.get("kind", ""), re.I):
        return []
    names = [s.lower().replace("ё", "е") for s in headings if s]
    code = values.get("code", "").upper()
    result = []

    def item(key, where, pattern, applies=True, conditional=False):
        """Сопоставляет заголовок с применимостью требования."""
        match = next((s for s in names if re.search(pattern, s)), None)
        status = (
            "неприменимо"
            if not applies
            else "найдено"
            if match
            else "решение проектировщика"
            if conditional
            else "пропущено в заголовках"
        )
        result.append(dict(key=key, basis=where, status=status, evidence=match or ""))

    if kind == "auto":
        item("Вид объекта", "пп. 3.1–3.3", r"(?!)", conditional=True)
    else:
        linear = kind == "linear"
        for i, k in enumerate(config["sections"]["linear" if linear else "capital"], 1):
            item(
                k,
                f"п. 3.{2 if linear else 1}, раздел {i}",
                config["aliases"][k],
                conditional=k in config["conditional"] or k == "ТХ" and kind == "nonproduction",
            )
    if kind != "linear" and (
        re.search(r"(?:^|-)АР(?![А-Я])", code)
        or re.search(config["aliases"]["АР"], values.get("section", "").lower())
    ):
        for key, pattern in config["ar"].items():
            obj = {
                "з.1": "production",
                "з.2": "nonproduction",
                "л": "nonproduction",
                "л.1": "production",
            }.get(key)
            item(
                "АР " + key,
                "п. 13, " + key,
                pattern,
                not obj or kind in ("auto", obj),
                key in ("ж", "к", "м") or bool(obj and kind == "auto"),
            )
    return result
