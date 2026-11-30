# application/generate.py
"""Операция создания шильда; инфраструктура передаётся при сборке приложения."""

from application.ports import PlateRenderer
from core.timing import timed
from domain.plate import Plate


class GeneratePlate:
    """Проверяет данные и вызывает заменяемый renderer; ничего не сохраняет."""

    def __init__(self, renderer: PlateRenderer) -> None:
        """Принимает готовый адаптер без скрытого создания зависимостей."""
        self.renderer = renderer

    @timed("generate_plate")
    def execute(self, values: list[str]) -> str:
        """Возвращает файл; ошибки данных и renderer передаются вызывающему."""
        return self.renderer.render(Plate.create(values))
