# domain/plate.py
"""Чистые ограничения значений шильда; не зависят от HTTP и файлов."""

from dataclasses import dataclass


class InvalidPlate(ValueError):
    """Значения не помещаются в контракт утверждаемого макета."""


@dataclass(frozen=True)
class Plate:
    """Нормализованные значения шестнадцати полей в порядке макета."""

    values: tuple[str, ...]

    @classmethod
    def create(cls, values: list[str]) -> "Plate":
        """Проверяет число, длину и XML-совместимость полей без усечения."""
        if len(values) != 16:
            raise InvalidPlate("Требуется 16 полей.")
        normalized = tuple(value.strip() for value in values)
        for index, value in enumerate(normalized):
            if index < 2 and not value:
                raise InvalidPlate("Заполните изделие и описание.")
            if len(value) > (65 if index == 1 else 45):
                raise InvalidPlate("Слишком длинное значение поля.")
            if any(
                ord(char) < 32 or 0xD800 <= ord(char) <= 0xDFFF or ord(char) in (0xFFFE, 0xFFFF)
                for char in value
            ):
                raise InvalidPlate("Уберите переносы строк и служебные символы.")
        return cls(normalized)
