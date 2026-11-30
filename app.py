# app.py
"""Composition root: связывает адаптер SVG, use-case и HTTP без shared-зависимостей."""

import json
import logging

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from application.generate import GeneratePlate
from core.settings import ROOT, Settings
from infrastructure.svg import SvgRenderer
from web.routes import make_router


def create_app() -> FastAPI:
    """Собирает приложение; отсутствующие знаки приводят к ошибке до запуска."""
    settings = Settings()
    logging.basicConfig(
        level=settings.log_level,
        format="%(asctime)s level=%(levelname)s service=nameplates %(message)s",
    )
    catalog = json.loads((ROOT / "catalog.json").read_text(encoding="utf-8"))
    renderer = SvgRenderer(ROOT / "assets", [row[0] for row in catalog])
    service = GeneratePlate(renderer)
    application = FastAPI(title="Шильды НЕОТЕРМ", docs_url=None, redoc_url=None)
    application.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")
    application.include_router(make_router(service, ROOT, catalog))
    return application


app = create_app()
