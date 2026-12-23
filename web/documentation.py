"""Локальная очередь оформления. Контракт рассчитан на один процесс uvicorn."""

import asyncio
import contextlib
import hashlib
import logging
import os
import secrets
import shutil
import signal
import sys
import tempfile
import time
from pathlib import Path
from typing import Literal

import psutil
from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field

from application.documentation import history
from core.settings import ROOT
from infrastructure.import_jobs import MiB, read, write

LOG = logging.getLogger("documentation")
TTL = 3600
MAX_INPUT = 64 * MiB
BUSY = {"queued", "reading", "running", "uploading"}
PUBLIC = {
    "Cache-Control": "private, no-store",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}


class Source(BaseModel):
    """Объявленное имя не используется как локальный путь."""

    name: str = Field(min_length=1, max_length=255, pattern=r"^[^/\\\x00-\x1f]+$")
    size: int = Field(gt=0, le=48 * MiB)


class Manifest(BaseModel):
    """Предварительная квота до передачи данных."""

    files: list[Source] = Field(min_length=1, max_length=24)


class Unit(BaseModel):
    """Выбор соответствия без права подменять внутренний путь."""

    model_config = ConfigDict(extra="forbid", str_max_length=120)
    id: str
    role: Literal["text", "offer", "drawing", "title", "register", "spec"]
    sheet: str = ""
    code: str = ""
    caption: str = ""
    existing_stamp: bool = False
    drawing_kind: Literal["drawing", "product", "sketch", "identical"] = "drawing"
    standalone: bool = False
    change: str = ""
    material: str = ""
    mass: str = ""
    scale: str = ""


class Settings(BaseModel):
    """Номер предыдущей версии обязателен для каждой записи."""

    model_config = ConfigDict(extra="forbid", str_max_length=4000)
    revision: int = Field(ge=0, le=10000)
    units: list[Unit] = Field(min_length=1, max_length=250)
    gost: bool
    brand: bool
    pdf: bool
    standard: Literal["2026", "legacy"] = "2026"
    objectType: Literal["auto", "linear", "production", "nonproduction"] = "auto"
    repairSpec: bool = False
    volumes: str = ""
    baseCode: str = Field(default="", max_length=120)
    values: dict[str, str] = Field(max_length=32)
    edits: dict[str, str] = Field(default_factory=dict, max_length=1500)
    author: str = Field(default="", max_length=100)


class Task:
    """Изолирует рабочие версии, не изменяя принятую при сбое правки."""

    def __init__(self, manifest, key):
        """Создаёт временную область с ключом отдельной сессии."""
        self.key = hashlib.sha256(key.encode()).digest()
        self.owner = secrets.token_hex(6)
        self.root = Path(tempfile.mkdtemp(prefix="studio-"))
        self.files = manifest
        self.touch = time.monotonic()
        self.state = "upload"
        self.error = ""
        self.version = 0
        self.counter = 0
        self.accepted = False
        self.proc = None
        self.runner = None
        self.stage = self.root
        self.seconds = 0
        self.peak = 0
        self.disk = 0
        self.started = time.monotonic()
        write(self.root / "manifest.json", manifest)

    @property
    def output(self):
        """Каталог последней полностью собранной версии."""
        return self.root / str("v" + str(self.version))

    def stop(self):
        """Завершает всю группу конвертера и убирает файлы при отмене."""
        if self.proc and self.proc.returncode is None:
            with contextlib.suppress(ProcessLookupError, PermissionError):
                if os.name == "posix":
                    os.killpg(self.proc.pid, signal.SIGKILL)
                else:
                    self.proc.kill()
        if self.runner and not self.runner.done():
            self.runner.cancel()
        shutil.rmtree(self.root, ignore_errors=True)

    async def work(self, slots, revision):
        """Не загружает преобразование и рендер в процесс FastAPI."""
        self.state = "queued"
        start = time.monotonic()
        try:
            async with slots:
                self.state = "running" if revision else "reading"
                env = {
                    k: os.environ[k]
                    for k in ("PATH", "SYSTEMROOT", "WINDIR", "LANG")
                    if k in os.environ
                }
                env.update(
                    PYTHONDONTWRITEBYTECODE="1",
                    PYTHONUTF8="1",
                    OPENBLAS_NUM_THREADS="1",
                    OMP_NUM_THREADS="1",
                    PYTHONPATH=str(ROOT),
                    HOME=str(self.stage),
                    TMPDIR=str(self.stage),
                )
                proc = await asyncio.create_subprocess_exec(
                    sys.executable,
                    "-m",
                    "infrastructure.studio_worker",
                    str(self.root),
                    str(self.stage),
                    cwd=self.stage,
                    start_new_session=os.name == "posix",
                    env=env,
                    stdout=asyncio.subprocess.DEVNULL,
                    stderr=asyncio.subprocess.PIPE,
                )
                self.proc = proc
                async with asyncio.timeout(600):
                    pending = asyncio.create_task(proc.communicate())
                    while not pending.done():
                        try:
                            worker = psutil.Process(proc.pid)
                            mem = sum(
                                p.memory_info().rss
                                for p in [worker, *worker.children(recursive=True)]
                            )
                            self.peak = max(mem, self.peak)
                            self.disk = max(
                                self.disk,
                                sum(p.stat().st_size for p in self.root.rglob("*") if p.is_file()),
                            )

                            if mem > 1600 * MiB or shutil.disk_usage(self.root).free < 70 * MiB:
                                raise MemoryError
                        except (psutil.Error, FileNotFoundError):
                            pass
                        await asyncio.wait([pending], timeout=0.35)
                    _, trace = await pending
                if trace:
                    import re

                    for frame in re.findall(rb"\('studio_[a-z]+\.py', [0-9]+\)", trace)[-3:]:
                        LOG.warning("worker frame=%s", frame.decode())
                if (self.stage / "error.json").exists():
                    self.error = read(self.stage / "error.json")
                elif (
                    proc.returncode
                    or not (self.stage / ("result.json" if revision else "meta.json")).exists()
                ):
                    self.error = "Конвертер прервал работу. Проверьте формат и объём файлов."
                if self.error:
                    self.state = "preview" if self.version else "error"
                elif revision:
                    last = self.output
                    self.version = revision
                    self.accepted = False
                    self.state = "preview"
                    if last.exists():
                        shutil.rmtree(last, ignore_errors=True)
                else:
                    self.state = "ready"
        except (TimeoutError, MemoryError, OSError) as exc:
            self.error = "Превышено время или объём обработки. Разделите комплект и повторите."
            self.state = "preview" if self.version else "error"
            LOG.warning("worker stop=%s", type(exc).__name__)
        finally:
            if self.proc and self.proc.returncode is None and os.name == "posix":
                with contextlib.suppress(ProcessLookupError, PermissionError):
                    os.killpg(self.proc.pid, signal.SIGKILL)
            self.proc = None
            self.seconds += round(time.monotonic() - start, 2)
            if revision and self.error:
                shutil.rmtree(self.stage, ignore_errors=True)
            self.touch = time.monotonic()

    def schedule(self, slots, revision):
        """Резервирует состояние синхронно до передачи управления циклу событий."""
        self.state = "queued"
        self.error = ""
        self.runner = asyncio.create_task(self.work(slots, revision))


def attach_documentation(app):
    """Все маршруты чтения и записи проверяют право владельца и текущую версию."""
    api = APIRouter(prefix="/api/documentation")
    tasks = {}
    slots = asyncio.Semaphore(1)
    drawings = asyncio.Semaphore(1)

    def capacity(task):
        """Большой чертёж не задерживает обычное оформление Word."""
        return (
            drawings
            if any(f["name"].lower().endswith((".dwg", ".dxf")) for f in task.files)
            else slots
        )

    def expire():
        """Срок бездействия общий для оригиналов, правок, страниц и протокола."""
        for key, t in list(tasks.items()):
            if time.monotonic() - t.touch > TTL:
                tasks.pop(key).stop()

    async def sweep():
        """Убирает оставленные задания даже при отсутствии HTTP-запросов."""
        while True:
            await asyncio.sleep(45)
            expire()

    original = app.router.lifespan_context

    @contextlib.asynccontextmanager
    async def lifetime(application):
        """Закрывает подчинённые процессы при остановке приложения."""
        async with original(application) as context:
            cleaner = asyncio.create_task(sweep())
            try:
                yield context
            finally:
                cleaner.cancel()
                for task in tasks.values():
                    task.stop()
                tasks.clear()

    app.router.lifespan_context = lifetime

    @app.middleware("http")
    async def audit(request, call_next):
        """Не протоколирует тело, имена документов, токены и параметры URL."""
        response = await call_next(request)
        if request.url.path == "/":
            response.headers["Content-Security-Policy"] = (
                "default-src 'self'; connect-src 'self' blob:; img-src 'self' data: blob:; frame-src 'self' blob:; style-src 'self' 'unsafe-inline'; font-src 'self' data:; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'self'"
            )
        if request.url.path.startswith("/api/documentation"):
            response.headers.update(PUBLIC)
            LOG.info(
                "owner=%s job=%s revision=%s action=%s status=%s",
                getattr(request.state, "owner", "—"),
                getattr(request.state, "job", "—"),
                getattr(request.state, "version", 0),
                request.method + " " + getattr(request.scope.get("route"), "name", "unknown"),
                response.status_code,
            )
        return response

    def get(request, key, version=None):
        """Секрет никогда не передаётся в URL."""
        expire()
        task = tasks.get(key)
        digest = hashlib.sha256(request.headers.get("X-Document-Key", "").encode()).digest()
        if not task or not secrets.compare_digest(task.key, digest):
            raise HTTPException(404, "Документы недоступны или срок хранения истёк.")
        request.state.owner = task.owner
        request.state.job = key
        request.state.version = task.version
        task.touch = time.monotonic()
        if version is not None and (
            not version or version != task.version or task.state != "preview"
        ):
            raise HTTPException(409, "Эта версия уже недоступна.")
        return task

    @api.post("")
    async def create(body: Manifest, request: Request):
        """Регистрирует квоту и возвращает один ключ предъявителя на задание."""
        expire()
        if (
            len(tasks) >= 12
            or sum(f.size for f in body.files) > MAX_INPUT
            or sum(f.size for f in body.files)
            + sum(f["size"] for t in tasks.values() for f in t.files)
            > 210 * MiB
        ):
            raise HTTPException(413, "Превышена квота. До 64 МБ на комплект. Попробуйте позже.")
        if any(
            Path(f.name).suffix.lower() not in {".docx", ".doc", ".pdf", ".dxf", ".dwg"}
            for f in body.files
        ):
            raise HTTPException(415, "Нужен DOCX, DOC, PDF, DWG или DXF.")
        key = secrets.token_hex(16)
        token = secrets.token_urlsafe(32)
        tasks[key] = Task(body.model_dump()["files"], token)
        request.state.owner = tasks[key].owner
        request.state.job = key
        return dict(id=key, token=token)

    @api.put("/{key}", status_code=202)
    async def upload(key: str, request: Request):
        """Принимает поток в порядке манифеста без записи клиентских путей."""
        t = get(request, key)
        if t.state != "upload":
            raise HTTPException(409, "Комплект уже загружен.")
        t.state = "uploading"
        stream = aiter(request.stream())
        buf = b""
        try:
            async with asyncio.timeout(180):
                for i, item in enumerate(t.files):
                    directory = t.root / str(i)
                    directory.mkdir()
                    length = item["size"]
                    with (directory / ("original" + Path(item["name"]).suffix.lower())).open(
                        "xb"
                    ) as dest:
                        while length:
                            if not buf:
                                buf = await anext(stream, b"")
                            if not buf:
                                raise HTTPException(400, "Неполная загрузка.")
                            chunk, buf = buf[:length], buf[length:]
                            length -= dest.write(chunk)
                if buf or await anext(stream, b""):
                    raise HTTPException(413, "Размер не совпал.")
        except BaseException:
            tasks.pop(key, None)
            t.stop()
            raise
        if key not in tasks:
            raise HTTPException(409, "Загрузка отменена.")
        t.schedule(capacity(t), 0)
        return dict(state="queued")

    @api.get("/{key}")
    async def status(key: str, request: Request):
        """Передаёт карту или сводку лишь после завершённого этапа."""
        t = get(request, key)
        data = dict(
            state=t.state,
            revision=t.version,
            error=t.error,
            seconds=t.seconds,
            peak=t.peak,
            disk=t.disk,
            accepted=t.accepted,
        )
        if t.state in BUSY:
            with contextlib.suppress(OSError):
                data["step"] = read(t.stage / "step.json")
        elif t.state == "ready":
            data["meta"] = read(t.root / "meta.json")
        elif t.version:
            data["result"] = read(t.output / "result.json")
        return data

    @api.post("/{key}/format", status_code=202)
    async def format_version(key: str, body: Settings, request: Request):
        """Защищает от записи поверх занятой или более новой версии."""
        t = get(request, key)
        if (
            t.state not in ("ready", "preview", "error")
            or body.revision != t.version
            or not (t.root / "meta.json").exists()
        ):
            raise HTTPException(409, "Дождитесь завершения обработки или откройте текущую версию.")
        previous = read(t.output / "request.json") if t.version else None
        editable = (
            {b["key"] for p in read(t.output / "result.json")["pages"] for b in p["blocks"]}
            if previous
            else set()
        )
        if set(body.edits) - editable - set(previous["edits"] if previous else {}):
            raise HTTPException(422, "Блок больше недоступен.")
        if any(
            any(ord(c) < 32 and c not in "\t\n" for c in value)
            for value in [*body.edits.values(), *body.values.values()]
        ):
            raise HTTPException(422, "Недопустимый символ.")
        if any(not value.strip() for value in body.edits.values()):
            raise HTTPException(422, "Введите текст блока. Для удаления измените оригинал.")
        if any(len(value) > 240 for value in body.values.values()):
            raise HTTPException(422, "Слишком длинный реквизит.")
        req = body.model_dump()
        meta = read(t.root / "meta.json")
        if previous:
            texts = {
                b["key"]: b["value"]
                for p in read(t.output / "result.json")["pages"]
                for b in p["blocks"]
            }
            for k in body.edits:
                if k in texts:
                    previous["edits"].setdefault(k, texts[k])
        req["history"] = history(previous, req, meta, body.author.strip() or "Сеанс " + t.owner)
        t.counter += 1
        req["revision"] = t.counter
        t.stage = t.root / f"v{t.counter}"
        t.stage.mkdir()
        write(t.stage / "request.json", req)
        t.schedule(capacity(t), t.counter)
        return dict(state="queued")

    @api.get("/{key}/{version}/page/{page}")
    async def preview(key: str, version: int, page: int, request: Request):
        """Отдаёт растеризованную страницу фактического PDF."""
        task = get(request, key, version)
        path = task.output / f"{page}.png"
        if not path.is_file():
            raise HTTPException(404, "Страница отсутствует.")
        return FileResponse(path, media_type="image/png")

    @api.post("/{key}/{version}/accept")
    async def accept(key: str, version: int, request: Request):
        """Фиксирует однократное подтверждение последнего просмотра."""
        task = get(request, key, version)
        if read(task.output / "result.json")["blocked"]:
            raise HTTPException(409, "Устраните блокирующие замечания.")
        task.accepted = True
        return dict(accepted=True)

    @api.get("/{key}/{version}/file/{kind}")
    async def download(
        key: str, version: int, kind: Literal["docx", "pdf", "protocol", "json"], request: Request
    ):
        """Протокол открыт владельцу даже при запрете выдачи документов."""
        task = get(request, key, version)
        state = read(task.output / "result.json")
        if kind in ("docx", "pdf") and (
            state["blocked"] or not task.accepted or (kind == "pdf" and not state["pdf"])
        ):
            raise HTTPException(409, "Эта выгрузка не разрешена.")
        name = dict(
            docx="result.docx", pdf="document.pdf", protocol="protocol.html", json="audit.json"
        )[kind]
        return FileResponse(
            task.output / name,
            filename=f"studio-{version}-{name}",
            headers={
                "Content-Security-Policy": "sandbox; default-src 'none'; style-src 'unsafe-inline'"
            },
        )

    @api.delete("/{key}")
    async def delete(key: str, request: Request):
        """Удаляет все версии и отзывает доступ."""
        t = get(request, key)
        tasks.pop(key)
        t.stop()
        return Response(status_code=204)

    app.include_router(api)
