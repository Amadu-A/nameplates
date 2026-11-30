# infrastructure/svg.py
"""SVG-адаптер: XML-элементы экранируют текст; знаки загружаются при старте."""

import xml.etree.ElementTree as ET
from copy import deepcopy
from pathlib import Path

from domain.plate import Plate

NS = "http://www.w3.org/2000/svg"
ET.register_namespace("", NS)


def element(parent, tag, **attributes):
    """Добавляет SVG-элемент с заданными строковыми атрибутами."""
    return ET.SubElement(parent, f"{{{NS}}}{tag}", {k: str(v) for k, v in attributes.items()})


def text(parent, value, x, y, size=18, **attributes):
    """Добавляет пользовательский текст как XML-текст, а не разметку."""
    node = element(parent, "text", x=x, y=y, **{"font-size": size, **attributes})
    node.text = value


class SvgRenderer:
    """Строит самостоятельный SVG с вложенными векторными знаками."""

    def __init__(self, assets: Path, labels: list[str]) -> None:
        """Читает только четыре доверенных локальных знака; ошибка блокирует старт."""
        self.labels = labels
        self.marks = {}
        for name in ("logo", "made-in-russia", "eac", "qr"):
            node = ET.parse(assets / f"{name}.svg").getroot()
            if node.tag != f"{{{NS}}}svg":
                raise ValueError("Неверный формат векторного знака.")
            self.marks[name] = node

    def mark(self, parent, name, x, y, width, height) -> None:
        """Вставляет копию знака, сохраняя исходный viewBox и пропорции."""
        node = deepcopy(self.marks[name])
        node.attrib.update(
            {k: str(v) for k, v in {"x": x, "y": y, "width": width, "height": height}.items()}
        )
        parent.append(node)

    def render(self, plate: Plate) -> str:
        """Создаёт макет 200×150 мм в исходном порядке полей без внешних ссылок."""
        v = plate.values
        root = ET.Element(f"{{{NS}}}svg", width="200mm", height="150mm", viewBox="0 0 1000 750")
        element(root, "rect", width=1000, height=750, fill="white")
        element(root, "rect", x=10, y=10, width=980, height=730, fill="none", stroke="black")
        self.mark(root, "logo", 30, 28, 330, 48)
        group = element(root, "g", **{"font-family": "Arial,sans-serif", "fill": "black"})
        text(
            group,
            v[0],
            970,
            58,
            22,
            **{"text-anchor": "end", "textLength": 540, "lengthAdjust": "spacingAndGlyphs"},
        )
        text(
            group,
            v[1],
            500,
            105,
            22,
            **{"text-anchor": "middle", "textLength": 860, "lengthAdjust": "spacingAndGlyphs"},
        )
        for j in range(12):
            y = 126 + j * 41
            element(group, "path", d=f"M25 {y}H975 M640 {y}V{y + 41}", stroke="black", fill="none")
            if j == 8:
                text(group, "Мин. допустимая температура стенки", 35, y + 16, 15)
                text(group, "под расчётным давлением, °C", 35, y + 34, 15)
            else:
                text(group, self.labels[j + 2], 35, y + 27, 17)
            attributes = (
                {"textLength": 305, "lengthAdjust": "spacingAndGlyphs"}
                if len(v[j + 2]) > 24
                else {}
            )
            text(group, v[j + 2], 655, y + 27, 18, **attributes)
            if j == 10 and not v[12]:
                element(
                    group,
                    "rect",
                    x=660,
                    y=y + 5,
                    width=130,
                    height=31,
                    stroke="black",
                    fill="none",
                    **{"stroke-dasharray": "4 3"},
                )
        element(group, "path", d="M25 618H975", stroke="black")
        text(group, v[14], 35, 667, 20)
        text(group, v[15], 35, 704, 20)
        for args in [
            ("made-in-russia", 680, 636, 56, 87),
            ("eac", 770, 646, 65, 65),
            ("qr", 865, 631, 95, 95),
        ]:
            self.mark(root, *args)
        return ET.tostring(root, encoding="unicode")
