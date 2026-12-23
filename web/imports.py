"""Ограниченный HTTP-контракт импорта. Токен передаётся только в заголовке."""

import asyncio
from contextlib import asynccontextmanager, suppress

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from infrastructure.import_jobs import COUNT, PER_FILE, InvalidJob


class Upload(BaseModel):
    """Только имя для показа, длина и признак ограничения папки."""

    name: str = Field(min_length=1, max_length=255, pattern=r"^[^/\\\x00-\x1f]+$")
    size: int = Field(ge=0, le=PER_FILE)
    withheld: bool = False


class Manifest(BaseModel):
    """Размер комплекта ограничен до начала передачи бинарных данных."""

    files: list[Upload] = Field(min_length=1, max_length=COUNT)


class View(BaseModel):
    """Прямоугольник в системе координат повёрнутого листа."""

    model_config = ConfigDict(allow_inf_nan=False)
    doc: str = Field(max_length=64)
    n: int = Field(gt=0)
    box: tuple[float, float, float, float]
    full: bool = False
    traces: list[tuple[float, float, float, float]] = Field(default_factory=list, max_length=3)


def attach_imports(app, jobs):
    """Добавляет обработчики и фоновую очистку без изменения существующих маршрутов."""

    async def janitor():
        """Проверяет срок хранения после старта и раз в минуту."""
        while True:
            await run_in_threadpool(jobs.sweep)
            await asyncio.sleep(60)

    @asynccontextmanager
    async def life(_):
        """Останавливает периодическую очистку при штатном выходе."""
        task = asyncio.create_task(janitor())
        try:
            yield
        finally:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

    router = APIRouter(prefix="/api/imports", lifespan=life)

    @app.exception_handler(InvalidJob)
    async def failure(request, error):
        """Не раскрывает пути хранилища и детали декодера."""
        return JSONResponse(
            {"detail": error.reason},
            status_code=error.status,
            headers={"Cache-Control": "no-store"},
        )

    def owner(key: str, request: Request):
        """Проверяет секрет до чтения текущего состояния."""
        return jobs.access(key, request.headers.get("X-Import-Key", ""))

    @router.post("")
    async def start(request: Request):
        """Резервирует квоту и возвращает два независимых случайных идентификатора."""
        raw = bytearray()
        async for part in request.stream():
            if len(raw) + len(part) > 65536:
                raise HTTPException(413, "Слишком большой список файлов.")
            raw.extend(part)
        try:
            manifest = Manifest.model_validate_json(raw)
        except ValueError as exc:
            raise HTTPException(422, "Проверьте имена и размеры. До 48 файлов по 32 МБ.") from exc
        return JSONResponse(
            await run_in_threadpool(jobs.create, manifest.model_dump()["files"]),
            headers={"Cache-Control": "no-store"},
        )

    @router.put("/{key}", status_code=202)
    async def submit(request: Request, path=Depends(owner)):
        """Принимает единый поток файлов в порядке манифеста."""
        try:
            await asyncio.wait_for(jobs.upload(path, request.stream()), 120)
        except TimeoutError as exc:
            raise HTTPException(408, "Загрузка прервалась. Попробуйте ещё раз.") from exc
        return {"state": "queued"}

    @router.get("/{key}")
    def poll(path=Depends(owner)):
        """Отдаёт прогресс и законченные карточки только владельцу."""
        return JSONResponse(jobs.status(path), headers={"Cache-Control": "no-store"})

    @router.post("/{key}/fragment")
    def proof(view: View, path=Depends(owner)):
        """Предоставляет только инертное изображение."""
        return Response(
            jobs.image(path, **view.model_dump()),
            media_type="image/png",
            headers={"Cache-Control": "no-store"},
        )

    @router.delete("/{key}", status_code=204)
    def cancel(path=Depends(owner)):
        """Инвалидирует как ожидающее задание, так и готовый комплект."""
        jobs.cancel(path)
        return Response(status_code=204)

    app.include_router(router)
