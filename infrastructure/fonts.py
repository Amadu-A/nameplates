"""Локальные шрифты: метаданные OpenType, HarfBuzz и автономные подмножества."""

import base64
from io import BytesIO
from pathlib import Path

import uharfbuzz as hb
from fontTools import subset
from fontTools.ttLib import TTFont

from domain.layout import Measurement
from domain.plate import InvalidPlate

FONT_FILES = {"EuropeCond": "europecond.otf", "Segoe UI Semibold": "segoe-ui-semibold.ttf"}


class Fonts:
    """Загружает только проверенные файлы; системные шрифты и CDN не используются."""

    def __init__(self, directory: Path):
        """Проверяет семейство, кириллицу, базовые символы и разрешение встраивания."""
        self.paths, self.data, self.faces, self.info = {}, {}, {}, {}
        for family, filename in FONT_FILES.items():
            path = directory / filename
            raw = path.read_bytes()
            font = TTFont(BytesIO(raw))
            if font["name"].getDebugName(1) != family:
                raise ValueError(f"{filename}: неверное семейство шрифта.")
            if font["OS/2"].fsType & (2 | 0x200):
                raise ValueError(f"{filename}: запрещено встраивание контурного шрифта.")
            cmap = font.getBestCmap()
            required = "АБВГДЕЁЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯабвгдеёжзийклмнопрстуфхцчшщъыьэюя0123456789ABCxyz°±"
            if any(ord(c) not in cmap for c in required):
                raise ValueError(f"{filename}: не хватает обязательных символов.")
            self.paths[family], self.data[family] = path, raw
            face = hb.Face(raw)
            self.faces[family] = (face, frozenset(cmap))
            self.info[family] = {
                "file": filename,
                "family": family,
                "style": font["name"].getDebugName(2),
                "format": "OpenType/CFF" if "CFF " in font else "TrueType",
                "fsType": font["OS/2"].fsType,
                "units_per_em": font["head"].unitsPerEm,
                "cap_height": getattr(font["OS/2"], "sCapHeight", font["head"].unitsPerEm * 0.7),
                "missing_technical": [c for c in "³²°C±Ø" if ord(c) not in cmap],
            }

    def supports(self, value: str, font: str) -> bool:
        """Проверяет весь фрагмент по Unicode cmap выбранного файла."""
        return all(ord(c) in self.faces[font][1] for c in value)

    def measure(self, value: str, size: float, font: str) -> Measurement:
        """Измеряет продвижение, кернинг и видимые границы глифов в миллиметрах."""
        missing = sorted({c for c in value if not self.supports(c, font)})
        if missing:
            raise InvalidPlate(f"Шрифт {font} не содержит символы: {', '.join(missing)}.")
        face = self.faces[font][0]
        shaped_font = hb.Font(face)
        hb.ot_font_set_funcs(shaped_font)
        buffer = hb.Buffer()
        buffer.add_str(value)
        buffer.guess_segment_properties()
        hb.shape(shaped_font, buffer, {"kern": True, "liga": False, "clig": False})
        cursor, bounds = 0, []
        for glyph, position in zip(buffer.glyph_infos, buffer.glyph_positions):
            ext = shaped_font.get_glyph_extents(glyph.codepoint)
            if ext and (ext.width or ext.height):
                left = cursor + position.x_offset + ext.x_bearing
                top = -position.y_offset - ext.y_bearing
                bounds.append((left, top, left + ext.width, top - ext.height))
            cursor += position.x_advance
        factor = size / face.upem
        box = (
            (
                min(b[0] for b in bounds),
                min(b[1] for b in bounds),
                max(b[2] for b in bounds),
                max(b[3] for b in bounds),
            )
            if bounds
            else (0, 0, 0, 0)
        )
        return Measurement(cursor * factor, *(coordinate * factor for coordinate in box))

    def css(self, texts) -> str:
        """Встраивает только используемые символы, соблюдая запрет subset при его наличии."""
        css = []
        for family in FONT_FILES:
            content = "".join(r.value for t in texts for r in t.runs if r.font == family)
            font = TTFont(BytesIO(self.data[family]))
            if not font["OS/2"].fsType & 0x100:
                options = subset.Options()
                options.drop_tables += ["FFTM"]
                options.layout_features = ["kern"]
                sub = subset.Subsetter(options=options)
                sub.populate(text=content)
                sub.subset(font)
            stream = BytesIO()
            font.save(stream)
            encoded = base64.b64encode(stream.getvalue()).decode("ascii")
            css.append(
                f"@font-face{{font-family:'{family}';src:url(data:font/otf;base64,{encoded});}}"
            )
        return "\n".join(css)
