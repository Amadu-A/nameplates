# web/routes.py
"""Тонкий HTTP-слой: схемы, страницы и преобразование предметных ошибок."""

from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, ConfigDict, Field

from application.generate import GeneratePlate
from domain.plate import InvalidPlate


class GenerateRequest(BaseModel):
    """Ограниченный transport-контракт; предметная проверка остаётся в domain."""

    model_config = ConfigDict(extra="forbid")
    values: list[str] = Field(min_length=16, max_length=16)


def make_router(service: GeneratePlate, root: Path, catalog: list) -> APIRouter:
    """Получает готовые зависимости из composition root."""
    router = APIRouter()

    @router.get("/")
    def index() -> FileResponse:
        """Отдаёт единственную страницу редактора без бизнес-вычислений."""
        return FileResponse(root / "web" / "index.html")

    @router.get("/health")
    def health() -> dict[str, str]:
        """Подтверждает запуск приложения после загрузки обязательных знаков."""
        return {"status": "ok"}

    @router.get("/api/catalog")
    def fields() -> list:
        """Возвращает подписи и пример данных единого макета."""
        return catalog

    @router.post("/api/render")
    def render(command: GenerateRequest) -> Response:
        """Передаёт значения use-case и возвращает самостоятельный SVG."""
        try:
            result = service.execute(command.values)
        except InvalidPlate as error:
            raise HTTPException(422, str(error)) from error
        return Response(result, media_type="image/svg+xml", headers={"Cache-Control": "no-store"})

    return router
