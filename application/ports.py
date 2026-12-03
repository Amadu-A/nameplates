# application/ports.py
"""Контракт вывода шильда, позволяющий заменить SVG другим форматом."""

from typing import Protocol

from domain.layout import Layout
from domain.plate import Plate


class PlateRenderer(Protocol):
    """Порт формирования файла без привязки к HTTP."""

    def render(self, plate: Plate) -> str:
        """Возвращает самостоятельный документ с данными изделия."""
        ...

    def export(self, layout: Layout) -> str:
        """Сериализует готовую геометрию без повторного подбора координат."""
        ...


class LayoutExporter(Protocol):
    """Порт сериализации уже рассчитанного макета."""

    def pdf(self, layout: Layout) -> bytes:
        """Возвращает векторный PDF точного физического размера."""
        ...

    def dxf(self, layout: Layout) -> bytes:
        """Возвращает CAD-документ с редактируемым текстом."""
        ...
