# domain/plate.py
"""Данные изделия и защитные ограничения, независимые от транспорта и файлов."""

import math
from dataclasses import dataclass

LEGACY_IDS = (
    "order",
    "scheme",
    "volume",
    "material",
    "design_pressure",
    "test_pressure",
    "vessel_group",
    "design_temperature",
    "min_temperature",
    "year",
    "qc_stamp",
    "standard",
)
MAX_TEXT = 2048
MAX_PARAMETERS = 128
# Предельная страница PDF в используемой шкале 1 pt = 1/72 дюйма.
MAX_DOCUMENT_WIDTH_MM = 14_400 / 72 * 25.4


class InvalidPlate(ValueError):
    """Данные или геометрия не позволяют сформировать корректный шильд."""


def clean(value: str) -> str:
    """Проверяет XML-совместимость до удаления пробелов, ничего не обрезая."""
    if len(value) > MAX_TEXT:
        raise InvalidPlate(f"Поле длиннее защитного ограничения {MAX_TEXT} символов.")
    if any(ord(c) < 32 or 0xD800 <= ord(c) <= 0xDFFF or ord(c) in (0xFFFE, 0xFFFF) for c in value):
        raise InvalidPlate("Уберите переносы строк и служебные символы.")
    return value.strip()


@dataclass(frozen=True)
class Parameter:
    """Упорядоченный параметр со стабильным идентификатором для будущего импорта."""

    id: str
    label: str
    value: str = ""


@dataclass(frozen=True)
class Plate:
    """Входные данные без вычисленных координат и без зависимости от числа строк."""

    width: float
    designation: str
    description: str
    parameters: tuple[Parameter, ...]
    phone: str
    website: str

    @property
    def values(self) -> tuple[str, ...]:
        """Предоставляет прежнее представление для потребителей стандартного шаблона."""
        return (
            self.designation,
            self.description,
            *(p.value for p in self.parameters),
            self.phone,
            self.website,
        )

    @classmethod
    def create(cls, values: list[str], width: float = 200, labels=()) -> "Plate":
        """Принимает прежний запрос values только для известного исходного шаблона."""
        if len(values) != 16:
            raise InvalidPlate(
                "Запрос values требует 16 полей; для другого числа строк используйте parameters."
            )
        return cls.build(
            width,
            values[0],
            values[1],
            [
                Parameter(key, labels[i + 2] if labels else key, values[i + 2])
                for i, key in enumerate(LEGACY_IDS)
            ],
            values[14],
            values[15],
        )

    @classmethod
    def build(
        cls, width, designation, description, parameters, phone, website, *, draft=False
    ) -> "Plate":
        """Нормализует явную модель, проверяет идентификаторы и пустое клеймо."""
        try:
            numeric_width = float(width)
        except (OverflowError, ValueError, TypeError) as error:
            raise InvalidPlate("Ширина не представима конечным числом миллиметров.") from error
        if isinstance(width, bool) or not math.isfinite(numeric_width) or numeric_width <= 0:
            raise InvalidPlate("Ширина должна быть конечным положительным числом в миллиметрах.")
        if numeric_width > MAX_DOCUMENT_WIDTH_MM:
            raise InvalidPlate(
                f"Ширина превышает технический предел экспорта и печати ({MAX_DOCUMENT_WIDTH_MM:g} мм)."
            )
        designation, description, phone, website = map(
            clean, (designation, description, phone, website)
        )
        if not draft and (not designation or not description):
            raise InvalidPlate("Заполните изделие и описание.")
        if len(parameters) > MAX_PARAMETERS:
            raise InvalidPlate(f"Допускается не более {MAX_PARAMETERS} параметров в одном запросе.")
        result = tuple(Parameter(clean(p.id), clean(p.label), clean(p.value)) for p in parameters)
        if any(not p.id or not p.label for p in result) or len({p.id for p in result}) != len(
            result
        ):
            raise InvalidPlate("У параметров должны быть непустые уникальные id и названия.")
        for p in result:
            if (
                p.id == "qc_stamp" or p.label.casefold() == "клеймо технического контроля"
            ) and p.value:
                raise InvalidPlate(
                    "Клеймо технического контроля должно иметь пустое значение; оно наносится при изготовлении."
                )
        if (
            sum(len(p.label) + len(p.value) for p in result)
            + sum(map(len, (designation, description, phone, website)))
            > 32768
        ):
            raise InvalidPlate("Суммарный объём текста превышает защитное ограничение запроса.")
        return cls(numeric_width, designation, description, result, phone, website)
