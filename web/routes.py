"""Тонкий HTTP-контракт: явные параметры, совместимость values и форматы экспорта."""

import re
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, ConfigDict, Field, StrictFloat, StrictInt

from application.generate import GeneratePlate
from domain.plate import LEGACY_IDS, MAX_PARAMETERS, MAX_TEXT, InvalidPlate, Parameter, Plate


class ParameterRequest(BaseModel):
    """Транспортный параметр со стабильным идентификатором."""

    model_config = ConfigDict(extra="forbid", str_max_length=MAX_TEXT)
    id: str
    label: str
    value: str = ""


class GenerateRequest(BaseModel):
    """Ограниченный запрос; values и явная модель не могут смешиваться."""

    model_config = ConfigDict(extra="forbid", str_max_length=MAX_TEXT, allow_inf_nan=False)
    width: StrictFloat | StrictInt = 200
    values: list[str] | None = Field(default=None, min_length=16, max_length=16)
    designation: str | None = None
    description: str | None = None
    parameters: list[ParameterRequest] | None = Field(default=None, max_length=MAX_PARAMETERS)
    phone: str | None = None
    website: str | None = None

    def plate(self, labels, *, draft=False) -> Plate:
        """Переводит транспортный контракт в общую модель domain."""
        if self.values is not None:
            if any(
                v is not None
                for v in (
                    self.designation,
                    self.description,
                    self.parameters,
                    self.phone,
                    self.website,
                )
            ):
                raise InvalidPlate("Передайте values либо явные поля изделия, не оба варианта.")
            return Plate.create(self.values, self.width, labels)
        if self.designation is None or self.description is None or self.parameters is None:
            raise InvalidPlate("Требуются designation, description и parameters.")
        return Plate.build(
            self.width,
            self.designation,
            self.description,
            [Parameter(p.id, p.label, p.value) for p in self.parameters],
            self.phone or "",
            self.website or "",
            draft=draft,
        )


def filename(plate: Plate, geometry) -> str:
    """Создаёт безопасное переносимое имя из обозначения и фактических размеров."""
    source = "АБВГДЕЁЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯ"
    target = "A B V G D E E Zh Z I Y K L M N O P R S T U F Kh Ts Ch Sh Sch _ Y _ E Yu Ya".split()
    mapping = dict(zip(source, target))
    slug = "".join(mapping.get(c.upper(), c) for c in plate.designation)
    slug = re.sub(r"[^A-Za-z0-9_-]+", "_", slug).strip("_-")[:100] or "plate"
    return f"NEOTERM_{slug}_{geometry.W:g}x{geometry.V:g}"


def make_router(service: GeneratePlate, root: Path, catalog: list) -> APIRouter:
    """Связывает HTTP с готовыми зависимостями без независимой расчётной логики."""
    router = APIRouter()
    labels = [row[0] for row in catalog]

    @router.get("/")
    def index() -> FileResponse:
        """Отдаёт существующий редактор."""
        return FileResponse(root / "web" / "index.html")

    @router.get("/favicon.ico", include_in_schema=False)
    def favicon() -> FileResponse:
        """Отдаёт значок для клиентов, запрашивающих ICO в корне сайта."""
        return FileResponse(root / "static" / "favicon.ico", media_type="image/x-icon")

    @router.get("/health")
    def health() -> dict[str, str]:
        """Подтверждает старт после проверки шрифтов и векторов."""
        return {"status": "ok"}

    @router.get("/api/catalog")
    def fields() -> list:
        """Сохраняет старый каталог неизменным."""
        return catalog

    @router.get("/api/template")
    def template() -> dict:
        """Возвращает исходный пример с устойчивыми id и защитными ограничениями."""
        return {
            "width": 200,
            "designation": catalog[0][1],
            "description": catalog[1][1],
            "parameters": [
                {"id": key, "label": catalog[i + 2][0], "value": catalog[i + 2][1]}
                for i, key in enumerate(LEGACY_IDS)
            ],
            "phone": catalog[14][1],
            "website": catalog[15][1],
            "limits": {"text": MAX_TEXT, "parameters": MAX_PARAMETERS},
        }

    def prepare(command, *, draft=False):
        """Применяет один и тот же путь проверки для каждого endpoint."""
        try:
            plate = command.plate(labels, draft=draft)
            layout = service.prepare(plate)
            return plate, layout, service.report(layout)
        except InvalidPlate as error:
            raise HTTPException(422, str(error)) from error

    @router.post("/api/draft/layout")
    def draft_layout(command: GenerateRequest) -> dict:
        """Позволяет пустые строки заголовка только в режиме просмотра черновика."""
        plate, layout, report = prepare(command, draft=True)
        return {
            "filename": "DRAFT_" + filename(plate, layout.geometry),
            "report": report,
            "svg": service.renderer.export(layout) if not layout.errors else None,
        }

    @router.post("/api/layout")
    def calculate(command: GenerateRequest) -> dict:
        """Возвращает расчёт и актуальный SVG; невалидная геометрия доступна как диагностика."""
        plate, layout, report = prepare(command)
        return {
            "filename": filename(plate, layout.geometry),
            "report": report,
            "svg": service.renderer.export(layout) if not layout.errors else None,
        }

    @router.post("/api/render")
    def render(command: GenerateRequest) -> Response:
        """Сохраняет старый SVG endpoint с расширенной моделью данных."""
        plate, layout, report = prepare(command)
        if layout.errors:
            raise HTTPException(
                422,
                {
                    "message": "Макет не помещается. Исправьте данные или выберите другую ширину.",
                    "report": report,
                },
            )
        return Response(
            service.renderer.export(layout),
            media_type="image/svg+xml",
            headers={
                "Cache-Control": "no-store",
                "Content-Disposition": f'attachment; filename="{filename(plate, layout.geometry)}.svg"',
            },
        )

    @router.post("/api/export/{format}")
    def export(command: GenerateRequest, format: Literal["pdf", "dxf"]) -> Response:
        """Выгружает только корректный макет с теми же координатами, что у SVG."""
        plate, layout, report = prepare(command)
        if layout.errors:
            raise HTTPException(
                422, {"message": "Экспорт невозможен: макет не помещается.", "report": report}
            )
        result = service.exporter.pdf(layout) if format == "pdf" else service.exporter.dxf(layout)
        return Response(
            result,
            media_type="application/pdf" if format == "pdf" else "application/dxf",
            headers={
                "Cache-Control": "no-store",
                "Content-Disposition": f'attachment; filename="{filename(plate, layout.geometry)}.{format}"',
            },
        )

    return router
