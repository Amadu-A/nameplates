"""Самостоятельный редактируемый SVG из общей проверенной геометрии."""

import xml.etree.ElementTree as ET
from pathlib import Path

from domain.layout import INK, Layout, LayoutEngine
from domain.plate import InvalidPlate, Plate
from infrastructure.fonts import Fonts
from infrastructure.vectors import NS, Vectors


def element(parent, tag, **attributes):
    """Добавляет XML-элемент без интерполяции пользовательской разметки."""
    return ET.SubElement(parent, f"{{{NS}}}{tag}", {k: str(v) for k, v in attributes.items()})


class SvgRenderer:
    """Адаптер SVG и совместимость с исходным портом генератора."""

    def __init__(self, assets: Path, labels: list[str], fonts: Fonts | None = None):
        """Загружает доверенные векторы и локальные шрифты в composition root."""
        self.labels = labels
        self.vectors = Vectors(assets)
        self.fonts = fonts or Fonts(assets.parent / "static" / "fonts")
        self.engine = LayoutEngine(self.fonts, self.vectors.ratios)

    def render(self, plate: Plate) -> str:
        """Обеспечивает исходный порт, отклоняя геометрически неверный результат."""
        layout = self.engine.fit(plate)
        if layout.errors:
            raise InvalidPlate("; ".join(layout.errors))
        return self.export(layout)

    def export(self, layout: Layout) -> str:
        """Сериализует миллиметры, исходные знаки и встроенные подмножества шрифтов."""
        g = layout.geometry
        root = ET.Element(
            f"{{{NS}}}svg", width=f"{g.W:g}mm", height=f"{g.V:g}mm", viewBox=f"0 0 {g.W:g} {g.V:g}"
        )
        element(element(root, "defs"), "style").text = self.fonts.css(layout.texts)
        for shape in layout.shapes:
            attributes = {"id": shape.id, "stroke": INK, "stroke-width": g.t, "fill": "none"}
            if shape.kind == "mark":
                root.append(self.vectors.placed(shape))
            elif shape.kind == "rect":
                attributes["fill"] = "white" if shape.id == "outline" else "none"
                element(
                    root,
                    "rect",
                    x=shape.x,
                    y=shape.y,
                    width=shape.width,
                    height=shape.height,
                    rx=shape.radius,
                    **attributes,
                )
            elif shape.kind == "circle":
                element(
                    root,
                    "circle",
                    cx=shape.x + shape.radius,
                    cy=shape.y + shape.radius,
                    r=shape.radius,
                    **{**attributes, "stroke-dasharray": f"{4 * g.t} {2 * g.t}"},
                )
            elif shape.kind == "line":
                element(
                    root,
                    "line",
                    x1=shape.x,
                    y1=shape.y,
                    x2=shape.x + shape.width,
                    y2=shape.y,
                    **attributes,
                )
        for text in layout.texts:
            node = element(
                root,
                "text",
                x=text.x,
                y=text.y,
                fill=INK,
                **{
                    "data-field": text.id,
                    "font-family": text.font,
                    "font-size": text.size,
                    "text-anchor": text.anchor,
                    "font-kerning": "normal",
                    "font-variant-ligatures": "none",
                },
            )
            if len(text.runs) == 1 and text.runs[0].font == text.font:
                node.text = text.value
            else:
                for run in text.runs:
                    element(
                        node,
                        "tspan",
                        x=run.x,
                        y=run.y,
                        **{"font-family": run.font, "font-size": run.size, "text-anchor": "start"},
                    ).text = run.value
        return ET.tostring(root, encoding="unicode")
