"""Доверенные исходные векторы: загрузка и проверка исходных систем координат."""

import xml.etree.ElementTree as ET
from copy import deepcopy
from pathlib import Path

NS = "http://www.w3.org/2000/svg"
ET.register_namespace("", NS)


class Vectors:
    """Сохраняет оригинальные цвета, пропорции и ненулевые координаты viewBox."""

    def __init__(self, directory: Path):
        """Загружает четыре обязательных исходника до объявления приложения готовым."""
        self.nodes, self.boxes, self.ratios = {}, {}, {}
        for name in ("logo", "made-in-russia", "eac", "qr"):
            node = ET.parse(directory / f"{name}.svg").getroot()
            if node.tag != f"{{{NS}}}svg":
                raise ValueError("Неверный формат векторного знака.")
            box = tuple(map(float, node.attrib["viewBox"].split()))
            if len(box) != 4 or min(box[2:]) <= 0:
                raise ValueError("Неверный viewBox векторного знака.")
            self.nodes[name], self.boxes[name] = node, box
            self.ratios[name] = box[3] / box[2]

    def placed(self, shape):
        """Возвращает копию вектора с расчётными координатами в миллиметрах."""
        node = deepcopy(self.nodes[shape.id])
        node.attrib.update(
            {
                "x": str(shape.x),
                "y": str(shape.y),
                "width": str(shape.width),
                "height": str(shape.height),
            }
        )
        return node
