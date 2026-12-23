"""Автономный импорт локальных копий. Снимки не активируют новые редакции."""

import argparse
import hashlib
import io
import json
import re
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "examples/private/regulations"
TOKENS = re.compile(
    r"\\(?:([a-zA-Z]+)(-?\d+)? ?|'([a-fA-F0-9]{2})|(.))|([{}])|([^{}\\\r\n]+)", re.S
)
SKIP = {
    "fonttbl",
    "colortbl",
    "stylesheet",
    "info",
    "generator",
    "fldinst",
    "listtable",
    "listoverridetable",
    "xmlnstbl",
    "datastore",
    "themedata",
    "object",
    "shpinst",
}


def parse(raw, folder):
    """Текст, позиции рисунков и ячейки каждой строки, включая вложенные."""
    text = []
    images = []
    rows = []
    notes = []
    stack = []
    tables = {}
    skip = False
    code = "cp1251"
    uc = 1
    fallback = 0
    depth = 1
    picture = None
    for m in TOKENS.finditer(raw.decode("latin1")):
        w, num, h, s, b, literal = m.groups()
        if b == "{":
            stack.append((skip, code, uc, depth))
            continue
        if b == "}":
            if not stack:
                notes.append("лишняя скобка")
                continue
            if picture is not None and picture[0] == len(stack):
                try:
                    blob = bytes.fromhex("".join(picture[1]))
                    with Image.open(io.BytesIO(blob)) as img:
                        img.load()
                        name = f"fig-{len(images) + 1:03}.{img.format.lower()}"
                        (folder / name).write_bytes(blob)
                        images.append(
                            dict(file=name, size=img.size, sha256=hashlib.sha256(blob).hexdigest())
                        )
                        text.append(f" [рис.{len(images)}] ")
                except (ValueError, OSError) as exc:
                    notes.append(
                        f"Непрочитанный рисунок у позиции {m.start()} ({type(exc).__name__})"
                    )
                picture = None
            skip, code, uc, depth = stack.pop()
            continue
        if skip:
            continue
        if picture:
            if literal:
                picture[1].append(literal)
            continue
        if w == "pict":
            picture = (len(stack), [])
            continue
        if s == "*" or w in SKIP:
            skip = True
            continue
        if w == "ansicpg":
            code = f"cp{num}"
        if w == "uc":
            uc = int(num)
        if w == "u":
            text.append(chr(int(num) % 65536))
            fallback = uc
            continue
        if w == "bin":
            notes.append("Двоичный блок RTF, требуется проверка")
        if w == "itap":
            depth = max(1, int(num))
        if w in ("cell", "nestcell", "row", "nestrow"):
            n = max(2, depth) if w.startswith("nest") else depth
            row = tables.setdefault(n, {"depth": n, "cells": [], "start": 0})
            if w.endswith("cell"):
                row["cells"].append("".join(text[row["start"] :]).strip())
                text.append("\t")
                row["start"] = len(text)
            else:
                if not row["cells"]:
                    notes.append(f"Нет ячеек в строке {len(rows) + 1}")
                row.pop("start")
                rows.append(row)
                del tables[n]
                text.append("\n")
            continue
        if w == "trowd":
            if depth not in tables:
                tables[depth] = {"depth": depth, "start": len(text), "cells": []}
        if w == "intbl" and depth not in tables:
            tables[depth] = {"depth": depth, "start": len(text), "cells": []}
        if h or literal:
            value = (bytes.fromhex(h) if h else literal.encode("latin1")).decode(code, "replace")
        elif s:
            value = {"~": "\u00a0", "_": "‑", "\\": "\\", "{": "{", "}": "}"}.get(s, "")
        else:
            value = {
                "par": "\n",
                "line": "\n",
                "page": "\n",
                "tab": "\t",
                "emdash": "—",
                "endash": "–",
                "bullet": "•",
                "lquote": "‘",
                "rquote": "’",
                "ldblquote": "“",
                "rdblquote": "”",
            }.get(w, "")
        if fallback:
            fallback, value = max(0, fallback - len(value)), value[fallback:]
        if value:
            text.append(value)
    if stack or picture or any(t["cells"] for t in tables.values()):
        notes.append("Незакрытые группы")
    body = "".join(text).encode("utf-16", "surrogatepass").decode("utf-16", "replace")
    body = "\n".join(line.strip() for line in body.splitlines() if line.strip())
    if "�" in body:
        notes.append("Повреждённые символы")
    if len(images) != len(re.findall(rb"\\pict\b", raw)):
        notes.append("Не все изображения прочитаны")
    if len(rows) != len(re.findall(rb"\\(?:row|nestrow)\b", raw)):
        notes.append("Неполный разбор строк")
    return body, rows, images, notes


def save(path, data):
    """Пишет воспроизводимый локальный снимок."""
    path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n"
    )


def ingest(path, out=OUT):
    """Индексирует копию нормативного источника по содержимому."""
    raw = path.read_bytes()
    key = hashlib.sha256(raw).hexdigest()
    dest = out / key
    dest.mkdir(parents=True, exist_ok=True)
    body, rows, images, issues = parse(raw, dest)
    lines = body.splitlines()
    marks = {
        str(i): line[:110]
        for i, line in enumerate(lines, 1)
        if re.match(r"^(?:\d+(?:\.\d+)*\.?\s|Приложение|Рисунок|Таблица|Форма \d|[IVX]+\. )", line)
    }
    if not re.search("[а-я]{3}", body) or len(marks) < 10:
        issues.append("Не подтверждена структура")
    (dest / "text.txt").write_text(body, encoding="utf8", newline="\n")
    save(dest / "rows.json", rows)
    save(dest / "figures.json", images)
    save(dest / "index.json", marks)
    summary = dict(
        sha256=key,
        lines=len(lines),
        headings=len(marks),
        rows=len(rows),
        images=len(images),
        issues=issues,
    )
    save(dest / "summary.json", summary)
    return summary


def run():
    """Сравнивает версии и не меняет действующий профиль."""
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("folder", nargs="?", type=Path, default=ROOT / "docs/regulations")
    args = cli.parse_args()
    files = sorted(args.folder.glob("*.rtf"))
    if not files:
        cli.error("Нет локальных RTF")
    result = {f.name: ingest(f) for f in files}
    stamp = hashlib.sha256(json.dumps(result, sort_keys=True).encode()).hexdigest()[:16]
    save(OUT / (stamp + ".json"), result)
    for old in OUT.glob("????????????????.json"):
        if old.stem == stamp:
            continue
        prev = json.loads(old.read_text(encoding="utf8"))
        changes = {}
        for name in sorted(prev.keys() | result.keys()):

            def snapshot(d):
                """Читает строки только из существующего снимка."""
                if name not in d:
                    return []
                return (
                    (OUT / d[name]["sha256"] / "text.txt").read_text(encoding="utf8").splitlines()
                )

            if prev.get(name) != result.get(name):
                import difflib

                changes[name] = dict(
                    before=prev.get(name),
                    after=result.get(name),
                    lines=list(difflib.unified_diff(snapshot(prev), snapshot(result), lineterm="")),
                )
        save(OUT / f"diff-{old.stem}-{stamp}.json", changes)
    print(stamp, result)
    if any(v["issues"] for v in result.values()):
        raise SystemExit(1)


if __name__ == "__main__":
    run()
