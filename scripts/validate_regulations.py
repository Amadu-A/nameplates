"""Проверка воспроизводимости реестра, связей с обработчиками и локальным снимком."""

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from domain import documentation, regulations
from domain.regulations import registry
from infrastructure import studio_forms, studio_publish, studio_rules, studio_word
from infrastructure.studio_inputs import PILOT

ROOT = Path(__file__).resolve().parents[1]


def unique(pairs):
    """Отклоняет повторные ключи в пределах одной записи."""
    out = {}
    for k, v in pairs:
        if k in out:
            raise ValueError(f"Дубль ключа {k}")
        out[k] = v
    return out


def validate(data, config):
    """Проверяет обработчики, коллизии и полноту профилей."""
    ids = set()
    targets = set()
    for code, r in data.items():
        required = set(
            "id source protocol edition clause block condition exceptions parameters unit action severity tests handler".split()
        )
        if set(r) != required or not all(r.values()) or not isinstance(r["parameters"], dict):
            raise ValueError("Неполное правило " + code)
        if (
            code != r["id"]
            or code != r["protocol"]
            or code in ids
            or not re.fullmatch(r"[А-ЯЁ]+-\d\d", code)
        ):
            raise ValueError("ID " + code)
        if config["editions"].get(r["source"]) != r["edition"]:
            raise ValueError("Редакция " + code)
        ids.add(code)
        target = r["block"], r["condition"], r["source"]
        if target in targets:
            raise ValueError("Конфликт " + code)
        targets.add(target)
        if not any(
            callable(getattr(m, r["handler"].split(".")[-1], None))
            for m in (
                studio_forms,
                studio_rules.Audit,
                studio_rules,
                studio_word,
                studio_publish,
                documentation,
                regulations,
            )
        ):
            raise ValueError("Обработчик " + code)
        if not (ROOT / "tests" / r["tests"].split(":")[0]).exists():
            raise ValueError("Нет тестов " + code)
    if set(config["layers"]) != set(documentation.ROLES) or any(
        len(m) != 2 or not all(type(v) is bool for v in m) for m in config["layers"].values()
    ):
        raise ValueError("Профили")
    if set(config["forms"]) != set(
        "drawing identical sketch product text standalone volume composition".split()
    ) or any(len(m) != 2 or not set(m) <= {3, 4, 5, 6} for m in config["forms"].values()):
        raise ValueError("Формы")
    if config["frame"]["width"] + config["frame"]["left"] + config["frame"]["right"] != 210:
        raise ValueError("Рамка")
    for group in config["sections"].values():
        if len(set(group)) != len(group) or set(group) - config["aliases"].keys():
            raise ValueError("Неизвестный или повторный раздел")
    for section in ("aliases", "ar"):
        for pattern in config[section].values():
            re.compile(pattern)


def build(local=False):
    """Собирает реестр и при необходимости сверяет оригиналы и изображения."""

    def get(f):
        """Читает конфигурацию с контролем дублирующихся ключей."""
        return json.loads(
            (ROOT / "assets/studio" / f).read_text(encoding="utf-8"), object_pairs_hook=unique
        )

    config = get("pilot.json")
    rules = get("rules.json")
    if len(rules) != 75 or config != PILOT:
        raise ValueError("Проверьте исходные коды и редакцию.")
    result = registry(config, rules)
    validate(result, config)
    if local:
        pr = ROOT / "examples/private/regulations"
        index = json.loads((pr / (config["sources"] + ".json")).read_text(encoding="utf8"))
        for file, row in index.items():
            src = ROOT / "docs/regulations" / file
            if row["issues"] or hashlib.sha256(src.read_bytes()).hexdigest() != row["sha256"]:
                raise ValueError("Изменился источник, проверьте различия.")
            folder = pr / row["sha256"]
            text = (folder / "text.txt").read_text(encoding="utf-8")
            if "�" in text or len(text.splitlines()) != row["lines"]:
                raise ValueError("Проверить текст")
            figures = json.loads((folder / "figures.json").read_text(encoding="utf-8"))
            if (
                len(figures) != row["images"]
                or len(json.loads((folder / "rows.json").read_text(encoding="utf-8")))
                != row["rows"]
            ):
                raise ValueError("Состав")
            for image in figures:
                if (
                    hashlib.sha256((folder / image["file"]).read_bytes()).hexdigest()
                    != image["sha256"]
                ):
                    raise ValueError("Изменён рисунок")
    return dict(config=config, rules=result)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--local", action="store_true")
    cli.add_argument("--output", type=Path)
    args = cli.parse_args()
    data = build(args.local)
    payload = json.dumps(data, sort_keys=True, ensure_ascii=False, indent=2).encode()
    if args.output:
        args.output.write_bytes(payload)
    print("ТЗ 75, всего", len(data["rules"]), "SHA256", hashlib.sha256(payload).hexdigest())
