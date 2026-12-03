"""Единая геометрия в миллиметрах и проверка фактических границ макета v2.2."""

from dataclasses import asdict, dataclass, field
from math import hypot
from typing import Protocol

from domain.plate import Plate

INK = "#1B1918"


@dataclass(frozen=True)
class Measurement:
    """Ширина продвижения и фактические границы относительно базовой линии."""

    advance: float
    left: float
    top: float
    right: float
    bottom: float


class Metrics(Protocol):
    """Порт измерения реального шрифта без знания его файлового формата."""

    def measure(self, value: str, size: float, font: str) -> Measurement:
        """Возвращает реальные границы строки с учётом кернинга."""
        ...

    def supports(self, value: str, font: str) -> bool:
        """Проверяет наличие символов в конкретном шрифте."""
        ...


@dataclass(frozen=True)
class Geometry:
    """Расчётные величины без промежуточного округления."""

    W: float
    V: float
    L: float
    h_logo: float
    H: float
    a: float
    S: float
    H_k: float
    t: float
    R: float
    r: float

    @classmethod
    def calculate(cls, width: float, logo_ratio: float, size: float | None = None) -> "Geometry":
        """Вычисляет параметры; при подгонке меняются только зависящие от H."""
        h = min(8, max(3.5, width / 32)) if size is None else size
        return cls(
            width,
            0.75 * width,
            width / 3,
            width / 3 * logo_ratio,
            h,
            h / 2.6,
            1.05 * h,
            0.72 * h,
            h / 24,
            width / 57,
            h / 7.5,
        )


@dataclass(frozen=True)
class Run:
    """Редактируемый фрагмент текста, включая надстрочные цифры."""

    value: str
    x: float
    y: float
    size: float
    font: str


@dataclass(frozen=True)
class Text:
    """Строка, её базовая линия, выравнивание и измеренный прямоугольник."""

    id: str
    value: str
    x: float
    y: float
    size: float
    font: str
    anchor: str
    runs: tuple[Run, ...]
    box: tuple[float, float, float, float]
    advance: float


@dataclass(frozen=True)
class Shape:
    """Примитив или исходный знак; координаты в системе SVG (ось y вниз)."""

    id: str
    kind: str
    x: float
    y: float
    width: float
    height: float
    radius: float = 0

    @property
    def box(self):
        """Возвращает физические границы без абриса."""
        return self.x, self.y, self.x + self.width, self.y + self.height


@dataclass
class Layout:
    """Проверенный общий источник геометрии для SVG, PDF и DXF."""

    geometry: Geometry
    texts: list[Text] = field(default_factory=list)
    shapes: list[Shape] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    reductions: list[dict] = field(default_factory=list)
    wrapped: list[str] = field(default_factory=list)
    initial_H: float = 0
    row_count: int = 0

    def report(self) -> dict:
        """Возвращает пояснение отдельно от производственного изображения."""
        return {
            "geometry": asdict(self.geometry),
            "initial_H": self.initial_H,
            "final_H": self.geometry.H,
            "row_count": self.row_count,
            "valid": not self.errors,
            "errors": self.errors,
            "reductions": self.reductions,
            "wrapped": self.wrapped,
            "checks": [
                "Границы текста и рамки",
                "Просветы параметров",
                "Пересечения элементов и отверстий",
                "Зазор до контактов",
                "Границы шильда",
            ],
            "warnings": [],
            "ambiguities": [
                "ГОСТ/ТУ — обычная строка параметров.",
                "Производственный диапазон ширины и объединение строк не согласованы.",
                "Длинные обозначение и описание не сокращаются: требуется изменение данных или ширины.",
            ],
        }


def intersects(a, b, clearance=0):
    """Проверяет пересечение фактических прямоугольников с заданным зазором."""
    return (
        a[0] < b[2] + clearance
        and b[0] < a[2] + clearance
        and a[1] < b[3] + clearance
        and b[1] < a[3] + clearance
    )


class LayoutEngine:
    """Подбирает общий кегль, переносит названия и отклоняет непригодный макет."""

    def __init__(self, metrics: Metrics, ratios: dict[str, float]):
        """Принимает измеритель и реальные отношения высоты к ширине исходных знаков."""
        self.metrics, self.ratios = metrics, ratios

    def text(self, key, value, x, y, size, font="EuropeCond", anchor="start") -> Text:
        """Собирает строку из измеренных фрагментов с надстрочными ² и ³ при необходимости."""
        parts = []
        for char in value:
            superscript = char in "²³" and not self.metrics.supports(char, font)
            actual_font = (
                font if superscript or self.metrics.supports(char, font) else "Segoe UI Semibold"
            )
            part = (
                (str("²³".index(char) + 2), 0.6 * size, -0.4 * size, actual_font)
                if superscript
                else (char, size, 0, actual_font)
            )
            if parts and parts[-1][1:] == part[1:]:
                parts[-1] = (parts[-1][0] + part[0], *part[1:])
            else:
                parts.append(part)
        runs, boxes, cursor = [], [], 0
        for content, height, shift, actual_font in parts:
            m = self.metrics.measure(content, height, actual_font)
            runs.append(Run(content, cursor, y + shift, height, actual_font))
            if content.strip():
                boxes.append(
                    (cursor + m.left, y + shift + m.top, cursor + m.right, y + shift + m.bottom)
                )
            cursor += m.advance
        offset = x - cursor if anchor == "end" else x
        box = (
            (
                min(b[0] for b in boxes) + offset,
                min(b[1] for b in boxes),
                max(b[2] for b in boxes) + offset,
                max(b[3] for b in boxes),
            )
            if boxes
            else (x, y, x, y)
        )
        return Text(
            key,
            value,
            x,
            y,
            size,
            font,
            anchor,
            tuple(Run(r.value, r.x + offset, r.y, r.size, r.font) for r in runs),
            box,
            cursor,
        )

    def fit(self, plate: Plate) -> Layout:
        """Пробует шаг 0,25 мм до 3,5; затем один перенос названий на две строки."""
        initial = Geometry.calculate(plate.width, self.ratios["logo"]).H
        size, reductions = initial, []
        while True:
            layout = self.build(plate, size, wrap=False)
            if not layout.errors:
                break
            if size <= 3.5:
                layout = self.build(plate, size, wrap=True)
                break
            reductions.append({"H": size, "reasons": layout.errors})
            size = max(3.5, size - 0.25)
        layout.initial_H, layout.reductions = initial, reductions
        return layout

    def build(self, plate: Plate, size: float, wrap: bool) -> Layout:
        """Строит элементы по формулам v2.2 и проверяет их фактическое размещение."""
        g = Geometry.calculate(plate.width, self.ratios["logo"], size)
        layout = Layout(g)
        x, right, top = 6.5 + g.a, g.W - 6.5 - g.a, 4 + g.a
        frame_y = top + g.h_logo + g.H
        frame_h = 2 * g.S + 2 * g.a
        if g.W <= 13 + 2 * g.a or g.V <= 11:
            layout.errors.append("Ширина физически недостаточна для рамки, отступов и отверстий.")
            return layout
        layout.shapes.extend(
            [
                Shape("outline", "rect", g.t / 2, g.t / 2, g.W - g.t, g.V - g.t, g.R),
                Shape("title_frame", "rect", 6.5, frame_y, g.W - 13, frame_h, g.r),
                Shape("logo", "mark", x, top, g.L, g.h_logo),
            ]
        )
        for i, (cx, cy) in enumerate(((4, 4), (g.W - 4, 4), (4, g.V - 4), (g.W - 4, g.V - 4))):
            layout.shapes.append(Shape(f"hole_{i}", "circle", cx - 1.5, cy - 1.5, 3, 3, 1.5))
        mark_h = frame_y - g.a - top
        qr_w = mark_h / self.ratios["qr"]
        made_w = mark_h / self.ratios["made-in-russia"]
        layout.shapes.extend(
            [
                Shape("qr", "mark", right - qr_w, top, qr_w, mark_h),
                Shape(
                    "made-in-russia", "mark", right - qr_w - 2.5 - g.a - made_w, top, made_w, mark_h
                ),
                Shape(
                    "eac",
                    "mark",
                    right - g.h_logo / self.ratios["eac"],
                    g.V - 4 - g.a - g.h_logo,
                    g.h_logo / self.ratios["eac"],
                    g.h_logo,
                ),
            ]
        )
        frame = (6.5 + g.a, frame_y + g.t / 2, g.W - 6.5 - g.a, frame_y + frame_h - g.t / 2)
        for i, (key, value) in enumerate(
            (("designation", plate.designation), ("description", plate.description))
        ):
            item = self.text(key, value, x, frame_y + g.a + g.H + i * g.S, g.H)
            layout.texts.append(item)
            if (
                item.box[0] < frame[0]
                or item.box[2] > frame[2]
                or item.box[1] < frame[1]
                or item.box[3] > frame[3]
            ):
                layout.errors.append(
                    f"{key}: текст выходит за внутренние отступы рамки наименования."
                )
        baseline = frame_y + frame_h + g.S + g.a
        for p in plate.parameters:
            label = self.text(f"{p.id}:label", p.label, x, baseline, g.H)
            value = self.text(f"{p.id}:value", p.value, right, baseline, g.H, anchor="end")
            labels = [label]
            if value.box[0] - label.box[2] < 2 * g.a and wrap:
                candidates = []
                for cut in range(1, len(p.label)):
                    if p.label[cut] != " ":
                        continue
                    first = self.text(label.id, p.label[:cut], x, baseline, g.H)
                    second = self.text(
                        f"{p.id}:continued", p.label[cut + 1 :], x, baseline + g.S, g.H
                    )
                    if value.box[0] - first.box[2] >= 2 * g.a and second.box[2] <= right:
                        candidates.append((max(first.advance, second.advance), first, second))
                if candidates:
                    _, first, second = min(candidates, key=lambda candidate: candidate[0])
                    labels = [first, second]
                    layout.wrapped.append(p.id)
            if value.box[0] - labels[0].box[2] < 2 * g.a:
                layout.errors.append(
                    f"{p.id} ({p.label}): просвет между названием и значением меньше 2a."
                )
            else:
                start = labels[0].box[2] + g.a
                end = value.box[0] - g.a if p.value else right
                layout.shapes.append(
                    Shape(p.id + ":underline", "line", start, baseline, end - start, 0)
                )
            layout.texts.extend([*labels, value])
            layout.row_count += len(labels)
            baseline += g.S * len(labels)
        contact_top = g.V - 4 - g.a - g.S - g.H_k
        if plate.parameters and baseline - g.S > contact_top - g.H:
            layout.errors.append(
                "Последняя строка параметров ниже допустимой границы над контактами; уменьшите число строк или увеличьте ширину."
            )
        layout.texts.extend(
            [
                self.text("phone", plate.phone, x, g.V - 4 - g.a - g.S, g.H_k, "Segoe UI Semibold"),
                self.text("website", plate.website, x, g.V - 4 - g.a, g.H_k, "Segoe UI Semibold"),
            ]
        )
        self.validate(layout)
        return layout

    def validate(self, layout: Layout):
        """Проверяет реальные границы, абрисы, пары элементов и фиксированные отверстия."""
        g = layout.geometry
        corner = max(0, g.R + g.t / 2 - 4)
        if corner and hypot(corner, corner) + 1.5 + g.t / 2 > g.R - g.t / 2:
            layout.errors.append(
                "Крепёжные отверстия заходят на скругление контура. Уменьшите ширину."
            )
        objects = [(t.id, t.box) for t in layout.texts if t.value]
        for shape in layout.shapes:
            if shape.id == "outline":
                continue
            b = shape.box
            pad = g.t / 2 if shape.kind != "mark" else 0
            objects.append((shape.id, (b[0] - pad, b[1] - pad, b[2] + pad, b[3] + pad)))
        for key, box in objects:
            if min(box[0], box[1]) < g.a or box[2] > g.W - g.a or box[3] > g.V - g.a:
                if not key.startswith("hole_"):
                    layout.errors.append(f"{key}: нарушен отступ a от края шильда.")
            if box[0] < 0 or box[1] < 0 or box[2] > g.W or box[3] > g.V:
                layout.errors.append(f"{key}: элемент выходит за габариты шильда.")
        for i, (key, box) in enumerate(objects):
            for other, bounds in objects[i + 1 :]:
                if {key, other} & {"title_frame"} and {key, other} & {"designation", "description"}:
                    continue
                if intersects(box, bounds):
                    layout.errors.append(f"Пересечение элементов: {key} / {other}.")
        layout.errors = list(dict.fromkeys(layout.errors))
