"""Проверяет исходные сортаменты и разрешённые пары ПТО, выпускает компактный справочник."""

import argparse
import json
import re
from pathlib import Path
from zipfile import ZipFile

import openpyxl
from defusedxml import ElementTree


def collect(xlsx, docx):
    """Сверяет только применимые сортаменты, предложения ПТО хранит отдельно."""
    with ZipFile(docx) as z:
        xml = ElementTree.fromstring(z.read("word/document.xml"))
    text = " ".join(x.text or "" for x in xml.iterfind(".//{*}t"))
    book = openpyxl.load_workbook(xlsx, read_only=True, data_only=True, keep_links=False)
    try:
        sheets = {s.title: list(s.values) for s in book}
        rules = []
        for od, wall, dn in [(133, 4, 125), (273, 6, 250)]:
            if not re.search(rf"{od}\s*[×хx]\s*{wall}\s*→\s*DN\s*{dn}\b", text):
                raise ValueError(f"Нет подтверждения Ø{od}")
            rules.append(
                dict(od=od, wall=wall, dn=dn, source="D37", type="confirmed", scope="точная пара")
            )
        for od, wall, dn in [(57, None, 50), (89, None, 80), (219, 6, 200)]:
            refs = []
            for standard in ("10704", "8732", "8734"):
                matches = [
                    row[1]
                    for key, rows in sheets.items()
                    if standard in key
                    for row in rows
                    if row[0] == od
                ]
                if standard == "8734" and od == 219 and not matches:
                    continue
                if matches != [dn]:
                    raise ValueError(f"Проверить сортамент {standard}, Ø{od}")
                refs.append(standard)
            rules.append(
                dict(
                    od=od,
                    wall=wall,
                    dn=dn,
                    source="D38",
                    standards=refs,
                    type="reference",
                    scope="без ограничения стенки" if wall is None else "точная пара",
                )
            )
        confirmed = json.loads(
            (Path(__file__).resolve().parents[1] / "assets/dn-confirmations.json").read_text(
                encoding="utf-8"
            )
        )
        for item in confirmed["pairs"]:
            if not item["wall"] or not item["basis"] or not item["date"]:
                raise ValueError("Нет основания подтверждения")
            rules.append(
                dict(
                    **item,
                    source="Решение владельца от " + item["date"],
                    scope="точная пара",
                    type="confirmed",
                )
            )
        validate(rules)
        return rules
    finally:
        book.close()


def validate(rules):
    """Отказывает при неоднозначном пересечении стенок или сортаментов."""
    for i, a in enumerate(rules):
        for b in rules[i + 1 :]:
            if a["od"] != b["od"] or (a["wall"] and b["wall"] and a["wall"] != b["wall"]):
                continue
            if (
                a.get("standards")
                and b.get("standards")
                and set(a["standards"]).isdisjoint(b["standards"])
            ):
                continue
            raise ValueError("Пересечение правил DN")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("xlsx", type=Path)
    cli.add_argument("docx", type=Path)
    cli.add_argument("--version", required=True)
    cli.add_argument("--output", type=Path, required=True)
    args = cli.parse_args()
    payload = dict(version=args.version, rules=collect(args.xlsx, args.docx))
    args.output.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
