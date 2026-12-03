"""Воспроизводимые контрольные примеры; это тестовые макеты, не производственные эталоны."""

import json
from pathlib import Path

from application.generate import GeneratePlate
from core.settings import ROOT
from domain.plate import Parameter, Plate
from infrastructure.export import Exporter
from infrastructure.svg import SvgRenderer


def main():
    """Сохраняет исходные данные, SVG/PDF/DXF и диагностику полного примера 100 мм."""
    catalog = json.loads((ROOT / "catalog.json").read_text(encoding="utf-8"))
    renderer = SvgRenderer(ROOT / "assets", [r[0] for r in catalog])
    exporter = Exporter(renderer.fonts, renderer.vectors)
    service = GeneratePlate(
        renderer, renderer.engine, exporter, renderer.labels, renderer.fonts.info
    )
    original = Plate.create([r[1] for r in catalog], labels=renderer.labels)
    short = Plate.build(
        100,
        "ВКП-1",
        "Емкость",
        [
            Parameter("order", "Номер заказа", "ЗН00-000015"),
            Parameter("volume", "Объём, м³", "16,4"),
            Parameter("material", "Материал", "09Г2С"),
            Parameter("design_temperature", "Температура, °C", "50"),
            Parameter("year", "Год изготовления", "2026"),
            Parameter("qc_stamp", "Клеймо технического контроля", ""),
        ],
        original.phone,
        original.website,
    )
    directory = Path(ROOT / "examples")
    directory.mkdir(exist_ok=True)
    for name, plate in (("plate-100", short), ("plate-200", original)):
        layout = service.prepare(plate)
        if layout.errors:
            raise ValueError(layout.errors)
        data = {
            "width": plate.width,
            "designation": plate.designation,
            "description": plate.description,
            "parameters": [
                {"id": p.id, "label": p.label, "value": p.value} for p in plate.parameters
            ],
            "phone": plate.phone,
            "website": plate.website,
        }
        (directory / f"{name}.json").write_text(
            json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        (directory / f"{name}.svg").write_text(renderer.export(layout), encoding="utf-8")
        (directory / f"{name}.pdf").write_bytes(exporter.pdf(layout))
        (directory / f"{name}.dxf").write_bytes(exporter.dxf(layout))
        (directory / f"{name}-report.json").write_text(
            json.dumps(service.report(layout), ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    full100 = Plate.create(list(original.values), 100, renderer.labels)
    (directory / "full-100-rejected.json").write_text(
        json.dumps(service.report(service.prepare(full100)), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
