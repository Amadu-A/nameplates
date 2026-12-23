"""Очередь на локальном временном диске. Файловые блокировки общие для процессов сервера."""

import contextlib
import hashlib
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import psutil

from core.settings import ROOT

MiB = 1024**2
COUNT = 48
PER_FILE = 32 * MiB
TOTAL = 128 * MiB
PAGES = 480
TIMEOUT = 45
JOB_TIMEOUT = 240
TTL = 3600
MEMORY = 768
SLOTS = 2


class InvalidJob(Exception):
    """Ожидаемая ошибка доступа, состояния или квоты."""

    def __init__(self, status, reason):
        """Сохраняет только безопасное для отображения сообщение."""
        self.status = status
        self.reason = reason


def read(path):
    """Читает согласованный снимок."""
    return json.loads(path.read_text(encoding="utf-8"))


def write(path, data):
    """Обновляет состояние атомарной заменой в пределах одного тома."""
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    for attempt in range(8):
        try:
            tmp.replace(path)
            break
        except PermissionError:
            if os.name != "nt" or attempt == 7:
                raise
            time.sleep(0.025)


@contextlib.contextmanager
def lock(path):
    """Берёт неблокирующую межпроцессную блокировку, снимаемую ОС и при аварии."""
    with path.open("a+b") as f:
        try:
            if os.name == "nt":
                import msvcrt

                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            yield False
        else:
            yield True


class Jobs:
    """Изолирует загрузки по случайному имени и отдельному секрету владельца."""

    def __init__(self, root=None):
        """Использует только локальное временное хранилище, без пользовательских путей."""
        self.root = root or Path(tempfile.gettempdir()) / "neoterm-import-v2"
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        if self.root.is_symlink() or (
            os.name == "posix" and self.root.stat().st_uid != os.getuid()
        ):
            raise RuntimeError("Небезопасный временный каталог")

    def sweep(self):
        """Очищает закрытые и просроченные задания, в том числе оставшиеся после сбоя."""
        for p in self.root.iterdir():
            if not re.fullmatch("[a-f0-9]{32}", p.name) or p.is_symlink():
                continue
            with contextlib.suppress(OSError):
                created = (
                    (p / "manifest").stat().st_mtime
                    if (p / "manifest").exists()
                    else p.stat().st_mtime
                )
                if (p / "cancel").exists() or time.time() - min(created, p.stat().st_mtime) > TTL:
                    with lock(p / "lease") as free:
                        if not free:
                            continue
                    shutil.rmtree(p)

    def create(self, files):
        """Резервирует размер комплекта заранее, ограничивает число ожидающих операций."""
        total = sum(q["size"] for q in files)
        if (
            not 0 < len(files) <= COUNT
            or total > TOTAL
            or any(not 0 <= f["size"] <= PER_FILE for f in files)
        ):
            raise InvalidJob(413, "Допустимо до 48 файлов, 32 МБ на файл и 128 МБ на комплект.")
        self.sweep()
        with lock(self.root / "reservations") as free:
            if not free:
                raise InvalidJob(429, "Очередь занята. Повторите загрузку.")
            active = list(self.root.glob("*/manifest"))
            reserved = 0
            for m in active:
                with contextlib.suppress(FileNotFoundError):
                    reserved += read(m)["total"]
            if len(active) >= 24 or reserved + total > 448 * MiB:
                raise InvalidJob(
                    429, "Недостаточно места. Завершите предыдущую проверку или повторите позже."
                )
            path = self.root / secrets.token_hex(16)
            path.mkdir(mode=0o700)
            token = secrets.token_urlsafe(32)
            write(
                path / "manifest",
                dict(
                    secret=hashlib.sha256(token.encode()).hexdigest(),
                    files=files,
                    total=total,
                    created=time.time(),
                ),
            )
            write(path / "status", dict(state="upload", done=0))
        return dict(id=path.name, token=token)

    def access(self, key, token):
        """Не позволяет получить статус, рендер или результат по одному адресу."""
        p = self.root / key
        if re.fullmatch("[a-f0-9]{32}", key) and token and not (p / "cancel").exists():
            with contextlib.suppress(FileNotFoundError):
                data = read(p / "manifest")
                if (
                    secrets.compare_digest(
                        data["secret"], hashlib.sha256(token.encode()).hexdigest()
                    )
                    and time.time() - data["created"] < TTL
                ):
                    return p
        raise InvalidJob(
            404, "Документы недоступны или срок хранения истёк. Загрузите комплект повторно."
        )

    async def upload(self, path, stream):
        """Делит ограниченный поток по заявленным размерам и вычисляет SHA-256 без буфера комплекта."""
        with lock(path / "lease") as free:
            if not free or read(path / "status")["state"] != "upload":
                raise InvalidJob(409, "Этот комплект уже загружен.")
            files = read(path / "manifest")["files"]
            unique = {}
            buf = memoryview(b"")
            iterator = stream.__aiter__()
            for f in files:
                left = f["size"]
                sha = hashlib.sha256()
                temp = path / "incoming"
                with temp.open("wb") as target:
                    while left:
                        if (path / "cancel").exists():
                            raise InvalidJob(409, "Загрузка отменена.")
                        if not buf:
                            buf = memoryview(await anext(iterator, b""))
                            if not buf:
                                raise InvalidJob(400, "Передан неполный комплект.")
                        block, buf = buf[:left], buf[left:]
                        left -= len(block)
                        sha.update(block)
                        target.write(block)
                key = sha.hexdigest()
                if key in unique:
                    temp.unlink()
                else:
                    temp.replace(path / key)
                rec = unique.setdefault(key, dict(id=key, names=[], withheld=False))
                rec["names"].append(f["name"])
                rec["withheld"] |= f["withheld"] or bool(re.search(r"не\s*выдан", f["name"], re.I))
            if buf or await anext(iterator, b""):
                raise InvalidJob(413, "Объём не совпадает с заявленным.")
            write(path / "status", dict(state="queued", done=0, count=len(unique)))
        threading.Thread(
            target=self.process, args=(path, list(unique.values())), daemon=True
        ).start()

    @contextlib.contextmanager
    def slot(self, path, seconds):
        """Ограничивает число декодеров, включая произвольные запросы фрагментов."""
        end = time.monotonic() + seconds
        while time.monotonic() < end and not (path / "cancel").exists():
            for i in range(SLOTS):
                with lock(self.root / f"slot-{i}") as free:
                    if free:
                        yield
                        return
            time.sleep(0.12)
        raise InvalidJob(429, "Обработчики заняты. Повторите попытку.")

    def invoke(self, path, source, kind, **args):
        """Запускает процесс без shell, контролирует время, RSS и отзыв задания."""
        dest = path / secrets.token_hex(12)
        cmd = dict(
            path=str(source.resolve()),
            out=str(dest.resolve()),
            kind=kind,
            memory=MEMORY,
            timeout=TIMEOUT,
            **args,
        )
        env = {
            k: v
            for k, v in os.environ.items()
            if k.upper()
            in (
                "SYSTEMROOT",
                "PATH",
                "TEMP",
                "TMP",
                "TMPDIR",
                "LANG",
                "HOME",
                "VIRTUAL_ENV",
                "WINDIR",
            )
        }
        env.update(
            OPENBLAS_NUM_THREADS="1",
            OMP_NUM_THREADS="1",
            PYTHONDONTWRITEBYTECODE="1",
            PYTHONUTF8="1",
        )
        start = time.monotonic()
        peak = 0
        with subprocess.Popen(
            [sys.executable, "-m", "infrastructure.import_worker"],
            cwd=ROOT,
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=env,
        ) as proc:
            try:
                proc.stdin.write(json.dumps(cmd).encode())
                proc.stdin.close()
                monitor = psutil.Process(proc.pid)
                while proc.poll() is None:
                    with contextlib.suppress(psutil.Error):
                        peak = max(peak, monitor.memory_info().rss)
                    if (
                        (path / "cancel").exists()
                        or time.monotonic() - start > TIMEOUT
                        or peak > MEMORY * MiB
                    ):
                        proc.kill()
                        break
                    time.sleep(0.05)
            finally:
                if proc.poll() is None:
                    proc.kill()
        try:
            if proc.returncode or not dest.exists():
                return dict(
                    error="Разбор прерван по времени, памяти или ошибке декодера. Загрузите PDF частями."
                )
            if kind == "image":
                return dest.read_bytes()
            return dict(**read(dest), peak=peak)
        finally:
            dest.unlink(missing_ok=True)

    def process(self, path, files):
        """Обрабатывает документы по очереди, сбой одного сохраняет остальные."""
        started = time.monotonic()
        if (path / "cancel").exists() or not path.exists():
            return
        with lock(path / "lease") as free:
            if not free:
                return
            try:
                with self.slot(path, JOB_TIMEOUT):
                    docs = []
                    used = 0
                    left = PAGES
                    for i, f in enumerate(files):
                        if (path / "cancel").exists():
                            return
                        write(path / "status", dict(state="processing", done=i, count=len(files)))
                        if not any(
                            n.lower().endswith((".pdf", ".doc", ".docx", ".json"))
                            for n in f["names"]
                        ):
                            data = dict(
                                error="Формат не поддерживается. Для DWG приложите цифровой PDF или заполните вручную."
                            )
                        elif time.monotonic() - started > JOB_TIMEOUT:
                            data = dict(error="Время комплекта истекло. Приложите файл отдельно.")
                        else:
                            data = self.invoke(path, path / f["id"], "read", limit=min(180, left))
                        left -= len(data.get("pages", []))
                        length = len(json.dumps(data, ensure_ascii=False).encode())
                        if length + used > 8 * MiB:
                            data = dict(
                                error="Слишком много объектов чертежа. Приложите листы отдельным комплектом."
                            )
                        else:
                            used += length
                        data["withheld"] = data.get("withheld", False) or f["withheld"]
                        data.setdefault("role", "Ошибка")
                        data.update(id=f["id"], names=f["names"])
                        if data["role"] == "Скан":
                            data["error"] = (
                                "Нет текстового слоя. Нужен цифровой PDF или ручное заполнение."
                            )
                        docs.append(data)
                    if (path / "cancel").exists():
                        return
                    write(path / "inputs", docs)
                    try:
                        result = self.invoke(path, path / "inputs", "combine")
                    finally:
                        (path / "inputs").unlink(missing_ok=True)
                    if "error" in result:
                        raise ValueError
                    if (path / "cancel").exists():
                        return
                    write(path / "result", result)
                    write(
                        path / "status",
                        dict(
                            state="done",
                            done=len(files),
                            count=len(files),
                            seconds=round(time.monotonic() - started, 2),
                            peak=max([result["peak"]] + [d.get("peak", 0) for d in docs]),
                        ),
                    )
            except Exception:
                with contextlib.suppress(OSError):
                    write(
                        path / "status",
                        dict(
                            state="error",
                            error="Не удалось собрать комплект. Повторите загрузку или разделите документы.",
                        ),
                    )
        self.sweep()

    def status(self, path):
        """Обнаруживает оборванную обработку при перезапуске процесса сервера."""
        status = read(path / "status")
        if (
            status["state"] in ("queued", "processing")
            and time.time() - (path / "status").stat().st_mtime > 3
        ):
            with lock(path / "lease") as free:
                if free and read(path / "status") == status:
                    return dict(state="error", error="Обработка прервалась. Повторите загрузку.")
        if status["state"] == "done":
            status["result"] = read(path / "result")
        return status

    def image(self, path, doc, **view):
        """Разрешает рендер только внутри готового задания и только по PDF."""
        if not re.fullmatch("[a-f0-9]{64}", doc) or not any(
            d["id"] == doc and d.get("format") == "PDF" and 1 <= view["n"] <= len(d["pages"])
            for d in self.status(path).get("result", {}).get("documents", [])
        ):
            raise InvalidJob(404, "Лист недоступен.")
        with self.slot(path, 10):
            if (path / "cancel").exists() or not (path / doc).is_file():
                raise InvalidJob(404, "Документы удалены.")
            data = self.invoke(path, path / doc, "image", view=view)
        if not isinstance(data, bytes) or not data.startswith(b"\x89PNG"):
            raise InvalidJob(422, "Не удалось отобразить фрагмент.")
        return data

    def cancel(self, path):
        """Немедленно отзывает доступ, прерывает работу, убирает файлы при освобождении."""
        (path / "cancel").touch()
        self.sweep()
