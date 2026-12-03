"""Векторные PDF и DXF из той же геометрии, что используется в предпросмотре."""

import math
import xml.etree.ElementTree as ET
from io import BytesIO, StringIO

import ezdxf
from ezdxf import path as cadpath
from ezdxf.enums import TextEntityAlignment
from fontTools.pens.basePen import BasePen
from fontTools.svgLib.path import parse_path
from fpdf import FPDF

from domain.layout import Layout
from infrastructure.fonts import Fonts
from infrastructure.vectors import Vectors


class CadPen(BasePen):
    """Переносит SVG path в точные линии и кубические кривые CAD, инвертируя ось y."""

    def __init__(self, transform):
        """Принимает преобразование координат исходного viewBox в миллиметры CAD."""
        super().__init__(None)
        self.transform, self.paths, self.current = transform, [], None

    def _moveTo(self, point):
        """Начинает очередной подконтур."""
        self.current = cadpath.Path(self.transform(point))
        self.paths.append(self.current)

    def _lineTo(self, point):
        """Добавляет точный линейный участок."""
        self.current.line_to(self.transform(point))

    def _curveToOne(self, first, second, end):
        """Сохраняет кубическую кривую без растеризации."""
        self.current.curve4_to(self.transform(end), self.transform(first), self.transform(second))

    def _qCurveToOne(self, control, end):
        """Сохраняет квадратичный сегмент исходного знака."""
        self.current.curve3_to(self.transform(end), self.transform(control))

    def _closePath(self):
        """Замыкает текущий контур для корректного заполнения и отверстий."""
        self.current.close()

    def _endPath(self):
        """Сохраняет незамкнутый контур без добавления ложного отрезка."""


class Exporter:
    """Не рассчитывает размещение: только переводит общие элементы в целевой формат."""

    def __init__(self, fonts: Fonts, vectors: Vectors):
        """Получает готовые локальные ресурсы через composition root."""
        self.fonts, self.vectors = fonts, vectors

    def pdf(self, layout: Layout) -> bytes:
        """Создаёт страницу точного размера с OTF/CFF, Unicode-текстом и векторными знаками."""
        g = layout.geometry
        pdf = FPDF(unit="mm", format=(g.W, g.V))
        pdf.set_auto_page_break(False)
        pdf.set_margins(0, 0, 0)
        pdf.c_margin = 0
        for family, path in self.fonts.paths.items():
            pdf.add_font(family, fname=str(path))
        pdf.set_text_shaping(True, features={"kern": True, "liga": False, "clig": False})
        pdf.add_page()
        pdf.set_draw_color(27, 25, 24)
        pdf.set_text_color(27, 25, 24)
        pdf.set_fill_color(255, 255, 255)
        pdf.set_line_width(g.t)
        for shape in layout.shapes:
            if shape.kind == "mark":
                node = self.vectors.placed(shape)
                node.attrib.pop("x", None)
                node.attrib.pop("y", None)
                pdf.image(BytesIO(ET.tostring(node)), shape.x, shape.y, shape.width, shape.height)
            elif shape.kind == "rect":
                pdf.rect(
                    shape.x,
                    shape.y,
                    shape.width,
                    shape.height,
                    style="DF" if shape.id == "outline" else "D",
                    round_corners=True,
                    corner_radius=shape.radius,
                )
            elif shape.kind == "circle":
                pdf.set_dash_pattern(4 * g.t, 2 * g.t)
                pdf.ellipse(shape.x, shape.y, shape.width, shape.height)
                pdf.set_dash_pattern()
            elif shape.kind == "line":
                pdf.line(shape.x, shape.y, shape.x + shape.width, shape.y)
        for text in layout.texts:
            for run in text.runs:
                pdf.set_font(run.font, size=run.size * pdf.k)
                # cell поддерживает HarfBuzz; text() не применяет кернинг. При h=0
                # базовая линия cell находится на 0,3 кегля ниже текущего y.
                pdf.set_xy(run.x, run.y - 0.3 * run.size)
                pdf.cell(w=max(text.advance, 0.001), h=0, text=run.value)
        return bytes(pdf.output())

    def dxf(self, layout: Layout) -> bytes:
        """Создаёт настоящий DXF R2010 в мм с TEXT, HATCH, кривыми и пунктирными отверстиями."""
        g = layout.geometry
        doc = ezdxf.new("R2010", units=4)
        doc.header["$MEASUREMENT"] = 1
        doc.header["$LUNITS"] = 2
        model = doc.modelspace()
        doc.linetypes.new("HOLES", dxfattribs={"pattern": [6 * g.t, 4 * g.t, -2 * g.t]})
        for family, info in self.fonts.info.items():
            style = doc.styles.new(family.replace(" ", "_"), dxfattribs={"font": info["file"]})
            style.set_extended_font_data(family, bold=False, italic=False)
        common = {"true_color": 0x1B1918}
        for shape in layout.shapes:
            attrs = {**common, "layer": "GEOMETRY"}
            # DXF хранит дискретную толщину; точная t дополнительно записана как XDATA.
            if "NAMEPLATES" not in doc.appids:
                doc.appids.new("NAMEPLATES")
            if shape.kind == "mark":
                bx, by, bw, _ = self.vectors.boxes[shape.id]
                scale = shape.width / bw

                def transform(point):
                    """Переводит ненулевой viewBox исходного знака в CAD."""
                    return (
                        shape.x + (point[0] - bx) * scale,
                        g.V - shape.y - (point[1] - by) * scale,
                    )

                for node in self.vectors.nodes[shape.id].iter():
                    if node.tag.endswith("}path"):
                        pen = CadPen(transform)
                        parse_path(node.attrib["d"], pen)
                        color = int(node.attrib.get("fill", "#1b1918").lstrip("#"), 16)
                        cadpath.render_hatches(
                            model,
                            pen.paths,
                            edge_path=True,
                            dxfattribs={"true_color": color, "layer": shape.id},
                        )
                continue
            if shape.kind == "circle":
                entity = model.add_circle(
                    (shape.x + 1.5, g.V - shape.y - 1.5),
                    1.5,
                    dxfattribs={**attrs, "linetype": "HOLES"},
                )
            elif shape.kind == "line":
                entity = model.add_lwpolyline(
                    [(shape.x, g.V - shape.y), (shape.x + shape.width, g.V - shape.y)],
                    dxfattribs={**attrs, "const_width": g.t},
                )
            else:
                x, y, w, h, r = (
                    shape.x,
                    g.V - shape.y - shape.height,
                    shape.width,
                    shape.height,
                    shape.radius,
                )
                b = math.tan(math.pi / 8)
                vertices = [
                    (x + r, y, 0),
                    (x + w - r, y, b),
                    (x + w, y + r, 0),
                    (x + w, y + h - r, b),
                    (x + w - r, y + h, 0),
                    (x + r, y + h, b),
                    (x, y + h - r, 0),
                    (x, y + r, b),
                ]
                entity = model.add_lwpolyline(
                    vertices, format="xyb", close=True, dxfattribs={**attrs, "const_width": g.t}
                )
                if shape.id == "outline":
                    # Белая заливка ниже контура, включая CAD с тёмным фоном.
                    hatch = model.add_hatch(
                        color=7, dxfattribs={"true_color": 0xFFFFFF, "layer": "BACKGROUND"}
                    )
                    hatch.paths.add_polyline_path(vertices, is_closed=True)
                    model.set_redraw_order([(hatch.dxf.handle, "1"), (entity.dxf.handle, "2")])
            # Ближайшая допустимая DXF lineweight для окружностей; полилинии имеют точную ширину.
            if shape.kind == "circle":
                weights = [
                    5,
                    9,
                    13,
                    15,
                    18,
                    20,
                    25,
                    30,
                    35,
                    40,
                    50,
                    60,
                    70,
                    80,
                    90,
                    100,
                    106,
                    120,
                    140,
                    158,
                    200,
                    211,
                ]
                entity.dxf.lineweight = min(weights, key=lambda w: abs(w - g.t * 100))
            entity.set_xdata("NAMEPLATES", [(1000, shape.id), (1040, g.t)])
        for text in layout.texts:
            for run in text.runs:
                info = self.fonts.info[run.font]
                attrs = {
                    **common,
                    "style": run.font.replace(" ", "_"),
                    "layer": "TEXT",
                    "height": run.size * info["cap_height"] / info["units_per_em"],
                }
                entity = model.add_text(run.value, dxfattribs=attrs)
                if text.anchor == "end" and len(text.runs) == 1:
                    entity.set_placement((text.x, g.V - run.y), align=TextEntityAlignment.RIGHT)
                else:
                    entity.set_placement((run.x, g.V - run.y), align=TextEntityAlignment.LEFT)
        doc.set_modelspace_vport(g.V, center=(g.W / 2, g.V / 2))
        stream = StringIO()
        doc.write(stream)
        return stream.getvalue().encode("utf-8")
