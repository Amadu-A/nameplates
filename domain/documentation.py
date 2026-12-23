"""Правила документального профиля. Редакции и словари передаются извне."""

import re
from collections import defaultdict
from datetime import datetime

LABELS = {
    "code": "Обозначение",
    "object": "Наименование объекта",
    "stage": "Этап строительства",
    "kind": "Вид документации",
    "section": "Раздел",
    "volume": "Том",
    "part": "Часть",
    "book": "Книга",
    "org": "Организация",
    "sro": "Регистрационный номер СРО",
    "developer": "Разработал",
    "check": "Проверил",
    "lead": "Рук. гр.",
    "control": "Н. контр.",
    "chief": "ГИП",
    "date": "Дата",
    "agreed": "Согласовано",
    "agreeOrg": "Согласующая организация",
    "agreeDate": "Дата согласования",
    "approval": "Утверждаю",
    "copy": "Экз. №",
    "building": "Здание или сооружение",
    "correction": "Корректировка",
}
ROLES = {
    "text": "Текстовая часть",
    "drawing": "Графическая часть",
    "title": "Титул",
    "register": "Ведомость",
    "spec": "Спецификация",
    "offer": "Служебный документ",
}
SIGNERS = ("developer", "check", "lead", "control", "chief")
ALIASES = {
    "code": "шифр|обозначение документа",
    "object": "объект|наименование объекта строительства",
    "stage": "этап",
    "sro": "сро|регистрационный номер члена сро",
    "lead": r"руководитель группы|рук\.?\s*гр\.?",
    "control": r"н\.?\s*контр\.?|нормоконтроль",
    "chief": "главный инженер проекта",
    "org": "проектная организация|разработчик",
    "developer": r"разраб\.?",
    "check": r"пров\.?",
    "volume": "номер тома",
    "agreed": "согласовал",
    "kind": "вид",
    "section": "раздел проекта",
}
FORM = [
    "Поз.",
    "Наименование и техническая характеристика",
    "Тип, марка, обозначение документа, опросного листа",
    "Код продукции",
    "Поставщик",
    "Ед. измерения",
    "Количество",
    "Масса 1 ед., кг",
    "Примечание",
]
COLUMNS = [
    r"поз",
    r"наименован.*характерист",
    r"тип.*марк.*обознач",
    r"код.*продукц",
    r"поставщик",
    r"ед.*изм",
    r"кол(?:ич|во)",
    r"масс.*(?:ед|1)",
    r"примечан",
]
STANDARD = r"\b(?:ГОСТ(?:\s+Р)?|СП|СНиП)\s+\d+(?:[.-]\d+)*"
TITLE = re.compile(r"^(?:\d+(?:\.\d+){0,4}\.?\s+)?(?:спецификация|перечень оборудования)", re.I)


class DocumentError(Exception):
    """Диагностика, безопасная для владельца комплекта."""


def classify(text, graphic=False):
    """Выбирает роль из содержимого, не из имени файла."""
    start = text[:1200].lower().strip()
    if re.search(
        r"(?m)^\s*(?:\d+(?:\.\d+)*\.?\s+)?(?:спецификация|перечень оборудования)", start
    ) and ("поз" in start or start.startswith("спецификация")):
        return "spec"
    if re.search(r"(?m)^\s*ведомость (?:графич|рабоч|чертеж)", start):
        return "register"
    if graphic:
        return "drawing"
    if re.search(
        "коммерческое предложение|оффер|служебная записка|предложение о работе|паспорт|заявление",
        start,
    ):
        return "offer"
    if (
        re.search(r"титульный лист|(?:проектная|рабочая) документация", start)
        and "том " in start
        and len(text) < 1800
    ):
        return "title"
    return "text"


def clean_date(value):
    """Сокращает год только в корректной календарной дате."""
    for fmt in ("%d.%m.%Y", "%d.%m.%y", "%Y-%m-%d"):
        try:
            return datetime.strptime(value.strip(), fmt).strftime("%d.%m.%y")
        except ValueError:
            pass
    return ""


def extract(text):
    """Извлекает подписи с соседними значениями, включая строки таблиц."""
    lines = [x.strip() for x in text.splitlines() if x.strip()]
    for idx, line in enumerate(lines):
        if len(line) > 350:
            continue
        if re.fullmatch(r"(Проектная|Рабочая) документация", line, re.I):
            yield "kind", line.capitalize()
        if re.fullmatch(r"[\w./]{2,20}[-/][\w.-]+-[А-Я]{1,6}[\d.]*", line) and re.search(
            r"\d", line
        ):
            yield "code", line
        for key, label in sorted(LABELS.items(), key=lambda item: -len(item[1])):
            pattern = rf"(?:{re.escape(label)}|{ALIASES.get(key, '(?!)')})"
            match = re.fullmatch(pattern + r"(?:\s*[:–\t]\s*|\s+)(.{1,260})", line, re.I)
            if match:
                value = match[1]
            elif (
                idx + 1 < len(lines)
                and re.fullmatch(pattern + r":?", line, re.I)
                and len(lines[idx + 1]) <= 160
            ):
                value = lines[idx + 1]
                if value.lower() in [v.lower() for v in LABELS.values()]:
                    continue
            else:
                continue
            value = value.strip(" \t:–_").split("\t")[0]
            if key in ("date", "agreeDate"):
                value = clean_date(value)
            if key == "volume" and not re.fullmatch(r"[\d.]+[а-яa-z]?", value, re.I):
                continue
            if key == "kind":
                value = value.capitalize()
            if key == "code" and (" " in value or not re.search(r"\d", value)):
                continue
            if value:
                yield key, value
            break


def heading(text, style, profiles, code):
    """Учитывает роль раздела по профилю до анализа номера и стиля."""
    clean = re.sub(r"^\d+(?:\.\d+)*[.)]?\s*", "", text).strip(" .;")
    if len(text) > 260 or not clean:
        return 0
    if any(
        clean.casefold().replace("ё", "е") == name.casefold().replace("ё", "е")
        for key, names in profiles.items()
        if key == "*" or re.search(r"(?:^|-)" + re.escape(key) + r"(?![А-ЯЁA-Z])", code, re.I)
        for name in names
    ):
        return 1
    if m := re.search(r"(?:heading|заголовок)\s*([1-4])", style, re.I):
        return int(m[1])
    if style.startswith("НТ "):
        return {
            "НТ Заголовок": 1,
            "НТ Подзаголовок": 2,
            "НТ Подзаголовок 2": 3,
            "НТ ПодПодЗаголовок": 4,
        }.get(style, 0)
    if m := re.match(r"^(\d+(?:\.\d+){0,3})\.?\s+[А-ЯЁA-Z]", text):
        if len(text) < 156 and not re.match(r"\d{4}\s", text):
            return m[1].count(".") + 1
    if text.isupper() and len(text) > 5 and not re.search(r"[=:]|^ГОСТ|^СП ", text):
        return 1
    return 0


def missing_columns(rows):
    """Проверяет порядок и состав с учётом переносов и составной головки."""
    values = [
        "".join(row[i] if i < len(row) else "" for row in rows[:3]).lower()
        for i in range(max(map(len, rows), default=0))
    ]
    return [
        label
        for i, (label, pattern) in enumerate(zip(FORM, COLUMNS))
        if i >= len(values) or not re.search(pattern, re.sub(r"[\W_]+", "", values[i]))
    ]


def sheet_issues(units):
    """Ищет повтор, разрыв и перестановку по каждому самостоятельному обозначению."""
    groups = defaultdict(list)
    for unit in units:
        if unit["role"] == "drawing":
            groups[unit.get("code") or ""].append(unit.get("sheet", ""))
    for code, seq in groups.items():
        if len(seq) == 1 and not seq[0]:
            continue
        if any(not re.fullmatch(r"[0-9]{1,5}", str(k)) or int(k) == 0 for k in seq):
            yield code, "Укажите номера листов"
            continue
        nums = list(map(int, seq))
        missing = sorted(set(range(1, max(nums) + 1)) - set(nums))[:12]
        if missing:
            yield code, "Пропущены листы " + ", ".join(map(str, missing))
        if len(nums) != len(set(nums)):
            yield code, "Повтор номера листа"
        if nums != sorted(nums):
            yield code, "Проверьте порядок листов"


# Распознавание величины ограничено явной единицей. Не разбирать компоненты шифров.
MEASURE = r"(?:мм[²³]?|см[²³]?|кг|т|м[²³]?|кВт|МВт|Па|МПа|°[CС]|Гкал|км|В|кВ|л|Гц|%)(?!\w)"
AMOUNT = r"[+−-]?\d+(?:[.,]\d+)?"
START = r"(?<![\w./+−-])"


def normalize(text, *, context="body"):
    """Лексические правки без численного преобразования. Знаки ЕСКД 5.2.4 только в тексте."""
    if context in ("formula", "figure", "code") or re.search(r"[=∫√∑]|(?:https?|ftp)://", text):
        return
    rules = [
        ("ЧИС-13", r"(?<=\d) */час\b|(?<=[м³²тл]) */час\b", "/ч"),
        ("ЧИС-02", r"\bкв\.\s*мм\b", "мм²"),
        (
            "ЧИС-02",
            r"(?<![а-яА-Яa-zA-Z/.-])((?:м|с|д)?м)([23])\b",
            lambda m: m[1] + ("²" if m[2] == "2" else "³"),
        ),
        ("ЧИС-03", r"(?<=\d) *%", "\u00a0%"),
        ("ЧИС-04", r"№ *(?=\d)", "№\u00a0"),
        (
            "ЧИС-06",
            START + rf"(?:от\s+)?({AMOUNT})\s*(?:…|–|—|-|до)\s*({AMOUNT})\s*°[CС]\b",
            r"от \1 °С до \2 °С",
        ),
        ("ЧИС-07", r"(?<=\d)\s*х\s*(?=\d+(?:\s*" + MEASURE + r"|\b))", "×"),
        (
            "ЧИС-08",
            START + rf"(?:от\s+)?({AMOUNT})\s*[-–—…]\s*({AMOUNT})(?=\s*{MEASURE})",
            r"от \1 до \2",
        ),
    ]
    if context == "body":
        rules.append(
            (
                "ЧИС-05",
                START + rf"([+−-])\s*(?=\d+(?:[.,]\d+)?(?:\s+до\s+{AMOUNT})?\s*{MEASURE})",
                lambda m: "плюс " if m[1] == "+" else "минус ",
            )
        )
    rules.extend(
        [
            (
                "ЧИС-09",
                START
                + rf"([+−-]?\d+)\.(\d+)(?=(?:\s+до\s+(?:(?:минус|плюс)\s+)?{AMOUNT})?\s*{MEASURE})",
                r"\1,\2",
            ),
            ("ЧИС-10", r"(?<![\w/-])[Дд][Уу]\s*(?=\d+\b(?![-.]\w))", "DN"),
            ("ЧИС-11", r"\bСН4\b", "CH4"),
            (
                "ЧИС-11",
                r"(?i)(оксид углерода|угарный газ|концентрация|содержание)(\s+\(?)СО\b",
                r"\1\2CO",
            ),
            ("ЧИС-01", r"(?<=\d) *(?=" + MEASURE.replace("|%", "") + ")", "\u00a0"),
            ("СНД-05", r"(?<![\w/-])N\s*(?=87\b(?![-./]\w))", "№\u00a0"),
        ]
    )
    for key, pattern, sub in rules:
        after = re.sub(pattern, sub, text)
        if after != text:
            yield key, text, after
            text = after
