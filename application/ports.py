# application/ports.py
"""Контракт вывода шильда, позволяющий заменить SVG другим форматом."""

from typing import Protocol

from domain.plate import Plate


class PlateRenderer(Protocol):
    """Порт формирования файла без привязки к HTTP."""

    def render(self, plate: Plate) -> str:
        """Возвращает самостоятельный документ с данными изделия."""
        ...
