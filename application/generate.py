# application/generate.py
"""Операция создания шильда; инфраструктура передаётся при сборке приложения."""

from application.ports import LayoutExporter, PlateRenderer
from core.timing import timed
from domain.layout import Layout, LayoutEngine
from domain.plate import Plate


class GeneratePlate:
    """Проверяет данные и вызывает заменяемый renderer; ничего не сохраняет."""

    def __init__(
        self,
        renderer: PlateRenderer,
        engine: LayoutEngine | None = None,
        exporter: LayoutExporter | None = None,
        labels=(),
        fonts=None,
    ) -> None:
        """Принимает готовый адаптер без скрытого создания зависимостей."""
        self.renderer = renderer
        self.engine, self.exporter, self.labels = engine, exporter, labels
        self.fonts = fonts or {}

    @timed("generate_plate")
    def execute(self, values: list[str], width: float = 200) -> str:
        """Возвращает файл; ошибки данных и renderer передаются вызывающему."""
        return self.renderer.render(Plate.create(values, width, self.labels))

    @timed("calculate_layout")
    def prepare(self, plate: Plate) -> Layout:
        """Строит один макет для предпросмотра, диагностики и всех экспортов."""
        return self.engine.fit(plate)

    def report(self, layout: Layout) -> dict:
        """Дополняет расчёт фактически использованными шрифтами и ограничениями форматов."""
        report = layout.report()
        report["fonts"] = self.fonts
        report["warnings"] += [
            "EuropeCond: встраивание Preview & Print (fsType=4); для редактирования установите лицензированный шрифт отдельно.",
            "DXF не встраивает шрифты; установите их в CAD. Толщина CIRCLE округляется к доступной DXF lineweight; точная t сохранена в XDATA.",
            "QR-код взят из исходного вектора; проверьте сканирование пробного отпечатка.",
        ]
        if any(c in t.value for t in layout.texts for c in "²³"):
            report["warnings"].append(
                "Отсутствующие ²/³ набраны надстрочными цифрами EuropeCond размером 0,6H."
            )
        fallback = sorted(
            {
                r.value
                for t in layout.texts
                if t.font == "EuropeCond"
                for r in t.runs
                if r.font != t.font
            }
        )
        if fallback:
            report["warnings"].append(
                f"Символы {', '.join(fallback)} отсутствуют в EuropeCond и набраны Segoe UI Semibold; требуется согласование."
            )
        report["requires_approval"] = bool(fallback)
        return report
