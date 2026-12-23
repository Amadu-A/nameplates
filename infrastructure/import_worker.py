"""Одноразовый локальный декодер. Получает только служебные пути и проверенные параметры."""

import json
import sys
from pathlib import Path


def execute(cmd):
    """Ограничивает виртуальную память до импорта декодеров. Результат пишется в закрытую папку."""
    if sys.platform == "linux":
        import resource

        ceiling = cmd["memory"] * 1024**2
        resource.setrlimit(resource.RLIMIT_AS, (ceiling, ceiling))
        resource.setrlimit(resource.RLIMIT_CPU, (cmd["timeout"], cmd["timeout"] + 1))
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    path = Path(cmd["path"])
    if cmd["kind"] == "combine":
        from application.autofill import assemble

        rules = json.loads(Path("assets/dn.json").read_text(encoding="utf-8"))
        return assemble(json.loads(path.read_text(encoding="utf-8")), rules)
    from infrastructure.documents import analyze_pdf, analyze_word, fragment

    if cmd["kind"] == "image":
        return fragment(path, **cmd["view"])
    with path.open("rb") as f:
        header = f.read(8)
    if header.lstrip(b"\xef\xbb\xbf \r\n\t").startswith(b"{") or not header.strip():
        from application.supply import Snapshot

        if path.stat().st_size > 1024 * 1024:
            raise OverflowError
        try:
            return Snapshot(path.read_bytes().removeprefix(b"\xef\xbb\xbf")).document()
        except ValueError:
            return dict(error="Проверьте JSON состава поставки, позиции, количество и редакции.")
    if header.startswith(b"%PDF-"):
        return analyze_pdf(path, cmd["limit"])
    if header.startswith((b"\xd0\xcf\x11\xe0", b"PK")):
        return analyze_word(path)
    raise ValueError


if __name__ == "__main__":
    request = json.loads(sys.stdin.buffer.read())
    try:
        result = execute(request)
    except PermissionError:
        result = dict(error="Файл защищён. Приложите незашифрованный PDF.")
    except (MemoryError, OverflowError):
        result = dict(error="Превышено ограничение страниц, текста или памяти. Разделите документ.")
    except Exception:
        result = dict(
            error="Не удалось прочитать документ. Проверьте формат и целостность или приложите цифровой PDF."
        )
    payload = (
        result if isinstance(result, bytes) else json.dumps(result, ensure_ascii=False).encode()
    )
    if len(payload) <= 24 * 1024**2:
        Path(request["out"]).write_bytes(payload)
