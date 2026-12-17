"""Синтетический чертёж для HTTP и браузерных тестов, без закрытых данных."""

from pathlib import Path

import pymupdf as pdf

ROOT = Path(__file__).resolve().parents[1]


def sketch(reverse=False, colors=False, labels=True, flip=False, rotation=False, vessels=False):
    """Рисует две линии в системе листа с разрывом, именным штампом и парой треугольников."""
    doc = pdf.open()
    p = doc.new_page(width=842 if rotation else 1191, height=1191 if rotation else 842)
    p.set_rotation(270 if rotation else 0)

    def pt(x, y):
        """Переводит видимые координаты в систему записи PDF."""
        return pdf.Point(x, y) * p.derotation_matrix

    def text(x, y, value):
        """Использует шрифт приложения с русскими буквами."""
        p.insert_text(
            pt(x, y),
            value,
            fontfile=str(ROOT / "static/fonts/segoe-ui-semibold.ttf"),
            fontname="synthetic",
            fontsize=8,
            rotate=p.rotation,
        )

    text(408, 60, "Принципиальная схема")
    if vessels:
        text(851, 754, "Нео-Терм АТП/ГВС.77.9.А-5555")
        text(235, 110, "Управление ВАП")
    else:
        text(851, 754, "Нео-Терм АТП/КУ.77.9.А-5555")
    text(851, 736, "АБ00-7654.21.9-ТМ")
    text(851, 792, "Принципиальная схема")
    text(1090, 742, "Лист")
    text(1094, 767, "8")
    sign = -1 if reverse else 1
    x = 1030 if reverse else 170
    for i, y in enumerate([180, 405]):
        tint = (1, 0, 0) if not i else (0, 0, 1)
        if not colors:
            tint = (0, 0, 0)
        for start, end in ((4, 150), (155, 300)):
            p.draw_line(pt(x + sign * start, y), pt(x + sign * end, y), color=tint)
        towards = sign * (-1 if i or flip else 1)
        p.draw_polyline(
            [pt(x - 4 * towards, y - 3), pt(x - 4 * towards, y + 3), pt(x + 4 * towards, y)],
            fill=(0, 0, 0),
            color=None,
        )
        u = x - 64 if reverse else x + 15
        if labels:
            text(u, y - 5, ["От СЕТИ", "К СЕТИ"][i])
        text(u, y + 15, "Q=8,926 МВт")
        text(u, y + 26, ["G=27 м³/ч", "G=23 т/ч"][i])
        text(u, y + 37, ["Т1=104°C", "Т2=58°C"][i])
        text(u, y + 48, "Ø77х2,8")
    doc.new_page().insert_text((25, 35), "Index of drawings")
    if reverse:
        doc.select([1, 0])
    data = doc.tobytes()
    doc.close()
    return data
