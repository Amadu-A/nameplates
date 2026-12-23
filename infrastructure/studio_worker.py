"""Запуск одного этапа оформления в ограниченном процессе."""

import sys
import traceback
from pathlib import Path

from domain.documentation import DocumentError
from infrastructure.import_jobs import read, write
from infrastructure.studio_inputs import analyze, sandbox
from infrastructure.studio_publish import publish


def main(folder, out):
    """Передаёт статус атомарно. В диагностику не попадают реквизиты и пути файлов."""

    def progress(label):
        """Публикует только реально начатый этап."""
        write(out / "step.json", label)

    try:
        sandbox(out)
        if folder == out:
            analyze(folder, read(folder / "manifest.json"), progress)
        else:
            publish(folder, out, progress)
    except DocumentError as exc:
        write(out / "error.json", str(exc))
    except Exception as exc:
        frames = traceback.extract_tb(exc.__traceback__)
        print(
            type(exc).__name__,
            [
                (Path(f.filename).name, f.lineno)
                for f in frames
                if Path(f.filename).name.startswith("studio_")
            ],
            file=sys.stderr,
        )
        write(
            out / "error.json",
            "Файл не удалось преобразовать. Проверьте его формат, шрифты и защиту. Для чертежа можно приложить печатный PDF.",
        )


if __name__ == "__main__":
    main(*(Path(p).resolve() for p in sys.argv[1:]))
