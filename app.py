# app.py
"""Composition root: связывает адаптер SVG, use-case и HTTP без shared-зависимостей."""

import json
import logging

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from application.generate import GeneratePlate
from core.settings import ROOT, Settings
from infrastructure.export import Exporter
from infrastructure.fonts import Fonts
from infrastructure.import_jobs import Jobs
from infrastructure.svg import SvgRenderer
from web.documentation import attach_documentation
from web.imports import attach_imports
from web.routes import make_router


async def invalid_request(_request, error: RequestValidationError) -> JSONResponse:
    """Возвращает ошибки полей без исходных значений, включая непредставимые в JSON числа."""
    details = [{key: item[key] for key in ("type", "loc", "msg")} for item in error.errors()]
    return JSONResponse(status_code=422, content={"detail": details})


def create_app() -> FastAPI:
    """Собирает приложение; отсутствующие знаки приводят к ошибке до запуска."""
    settings = Settings()
    logging.basicConfig(
        level=settings.log_level,
        format="%(asctime)s level=%(levelname)s service=nameplates %(message)s",
    )
    for name in ("fontTools", "ezdxf", "fpdf"):
        logging.getLogger(name).setLevel(logging.WARNING)
    catalog = json.loads((ROOT / "catalog.json").read_text(encoding="utf-8"))
    fonts = Fonts(ROOT / "static" / "fonts")
    labels = [row[0] for row in catalog]
    renderer = SvgRenderer(ROOT / "assets", labels, fonts)
    exporter = Exporter(fonts, renderer.vectors)
    service = GeneratePlate(renderer, renderer.engine, exporter, labels, fonts.info)
    application = FastAPI(title="Шильды НЕОТЕРМ", docs_url=None, redoc_url=None)
    application.add_exception_handler(RequestValidationError, invalid_request)
    application.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")
    application.include_router(make_router(service, ROOT, catalog))
    attach_imports(application, Jobs())
    attach_documentation(application)
    return application


app = create_app()
