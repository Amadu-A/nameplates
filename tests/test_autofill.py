"""Синтетическая РД с независимыми цифрами, поворотами, перестановкой листов и конфликтами."""

import json
import os
import time
import zipfile

import pytest
from drawing_fixture import sketch
from fastapi.testclient import TestClient

from app import app
from application.autofill import assemble
from core.settings import ROOT
from domain.observations import diameters, field, preferred_edition
from infrastructure.documents import analyze_pdf, analyze_word
from infrastructure.import_jobs import TTL, InvalidJob, Jobs, lock, write

RULES = json.loads((ROOT / "assets/dn.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize(
    "reverse,colors,rotation", [(False, False, False), (True, True, False), (True, False, True)]
)
def test_digital(tmp_path, reverse, colors, rotation):
    """Перенос ввода вправо, поворот записи, чёрные линии и отсутствие рамки не меняют роль."""
    path = tmp_path / "Произвольное имя.pdf"
    path.write_bytes(sketch(reverse, colors, rotation=rotation))
    doc = analyze_pdf(path, 10)
    flow = doc["schemes"][0]
    assert flow["page"] == (2 if reverse else 1)
    assert not flow["frames"] and len(flow["arrows"]) == 2 and flow["preferred"]
    assert flow["arrows"][0]["parameters"]["G"][0]["unit"] == "м³/ч"
    assert flow["arrows"][1]["parameters"]["G"][0]["unit"] == "т/ч"
    node = assemble([dict(doc, id="abc")], RULES)["nodes"][0]
    v = node["editions"][0]["fields"]
    assert v["heat_load"]["value"] == "8,926" and v["heat_load"]["source"]["unit"] == "МВт"
    assert v["temp_supply"]["value"] == "104" and v["temp_return"]["value"] == "58"
    assert not v["coolant"]["value"] and not v["inlet_dn"]["value"]
    assert v["pipe"]["value"] == "77×2,8"
    assert node["selected"] == "abc"


@pytest.mark.parametrize("labels,flip", [(False, False), (True, True)])
def test_conflicting_line(tmp_path, labels, flip):
    """Противоречие стрелки и подписи не превращается в выбор по стороне или нагрузке."""
    path = tmp_path / "разное.pdf"
    path.write_bytes(sketch(labels=labels, flip=flip))
    doc = analyze_pdf(path, 10)
    assert not doc["schemes"][0]["preferred"]
    e = assemble([dict(doc, id="abc")], RULES)["nodes"][0]["editions"][0]
    assert e["flows"] and e["chosen"] is None and not e["fields"]["heat_load"]["value"]


def test_edition_conflict():
    """Два содержимых одного изменения, разные штампы и запрет выдачи."""
    a = dict(id="a", stamp="x", withheld=False, unknown=False, version=0)
    b = dict(a, id="b")
    assert preferred_edition([a, b]) is None
    b["version"] = 2
    assert preferred_edition([b, a]) == "b"
    assert preferred_edition([a, dict(b, unknown=True)]) is None
    assert preferred_edition([a, dict(b, stamp="y")]) is None
    assert preferred_edition([a, dict(b, withheld=True)]) == "a"
    assert preferred_edition([dict(b, withheld=True)]) is None
    assert (
        field([dict(status="review", value="4"), dict(status="review", value="7")])["value"] == ""
    )


@pytest.mark.parametrize(
    "od,wall,dn",
    [(77, 3, ""), (133, 3, ""), (133, 4, "125"), (273, 6, "250"), (57, 4, "50"), (89, 2, "80")],
)
def test_diameters(od, wall, dn):
    """Отсутствующее правило не подбирается по близости, разногласие с Ду блокирует выбор."""
    d = dict(id="a", pages=[dict(sheet="1")], revision="первая")
    pipe = dict(text="Размер", box=[2, 2, 4, 4], OD=str(od), wall=str(wall), unit="мм")
    line = dict(parameters=dict(pipe=pipe), nearby_DN=[])
    assert diameters(d, 1, line, RULES)["value"] == dn
    if dn:
        line["DN"] = dict(source=dict(text="DN12"), value="12", basis="подпись")
        assert diameters(d, 1, line, RULES)["status"] == "review"
        assert diameters(d, 1, line, RULES)["value"] == "12"


def test_word(tmp_path):
    """Текст таблицы, абзац и внешняя связь, которую декодер не открывает."""
    f = tmp_path / "опрос.docx"
    with zipfile.ZipFile(f, "w") as z:
        z.writestr(
            "word/document.xml",
            "<d><tbl><p><t>Опросный лист</t></p><p><t>Теплоноситель</t></p><p><t>Пар</t></p></tbl></d>",
        )
        z.writestr("word/_rels/document.xml.rels", '<Relationship TargetMode="External"/>')
    fact = analyze_word(f)["facts"][0]
    assert fact["value"] == "Пар" and fact["paragraph"] == 2


def test_withheld_survey(tmp_path):
    """Запрет в тексте ОЛ исключает подсказку даже при нейтральном имени файла."""
    f = tmp_path / "анкета.docx"
    with zipfile.ZipFile(f, "w") as archive:
        archive.writestr(
            "word/document.xml",
            "<d><p><t>НЕ ВЫДАНО</t></p><p><t>Теплоноситель Пар</t></p></d>",
        )
    survey = analyze_word(f)
    assert survey["withheld"] and survey["facts"]
    drawing = tmp_path / "узел.pdf"
    drawing.write_bytes(sketch())
    docs = [dict(analyze_pdf(drawing, 10), id="rd"), dict(survey, id="survey")]
    version = assemble(docs, RULES)["nodes"][0]["editions"][0]
    assert not version["fields"]["coolant"]["options"]


def test_preview_only():
    """Пустые названия разрешены только на маршруте черновика."""
    with TestClient(app) as c:
        data = dict(designation="", description="", parameters=[])
        res = c.post("/api/draft/layout", json=data).json()
        assert res["svg"] and res["filename"].startswith("DRAFT_")
        for path in ["layout", "render", "export/pdf", "export/dxf"]:
            assert c.post("/api/" + path, json=data).status_code == 422


def test_spool(tmp_path):
    """Отдельный процесс видит статус, потеря владельца распознаётся, TTL освобождает каталог."""
    j = Jobs(tmp_path)
    job = j.create([dict(name="тест.pdf", size=5)])
    other = Jobs(tmp_path)
    p = other.access(job["id"], job["token"])
    write(p / "status", {"state": "processing"})
    old = time.time() - TTL - 20
    os.utime(p / "status", (old, old))
    with lock(p / "lease") as free:
        assert free and j.status(p)["state"] == "processing"
    assert other.status(p)["state"] == "error"
    os.utime(p, (old, old))
    other.sweep()
    assert not p.exists()
    with pytest.raises(InvalidJob):
        j.create([dict(size=33 * 1024**2)])


def test_http_jobs():
    """Две сессии, поток, дубликат, повреждённый файл, повтор команды и защита картинок."""
    with TestClient(app) as c:
        data = sketch()
        batch = [data, data, b"bad"]
        files = [dict(name=f"input-{i}.pdf", size=len(b)) for i, b in enumerate(batch)]
        a, b = [c.post("/api/imports", json=dict(files=files)).json() for _ in range(2)]
        url = "/api/imports/" + a["id"]
        auth = {"X-Import-Key": a["token"]}
        wrong = {"X-Import-Key": b["token"]}
        try:
            assert c.get(url, headers=wrong).status_code == 404
            assert c.put(url, headers=auth, content=b"".join(batch)).status_code == 202
            assert c.put(url, headers=auth, content=b"").status_code == 409
            for _ in range(400):
                result = c.get(url, headers=auth).json()
                if result["state"] in ("done", "error"):
                    break
                time.sleep(0.15)
            first, bad = result["result"]["documents"]
            assert len(first["names"]) == 2 and bad["error"]
            view = dict(doc=first["id"], n=1, box=[20, 30, 40, 50])
            assert c.post(url + "/fragment", headers=wrong, json=view).status_code == 404
            assert c.post(url + "/fragment", headers=auth, json=view).content.startswith(b"\x89PNG")
        finally:
            c.delete(url, headers=auth)
            c.delete("/api/imports/" + b["id"], headers=wrong)
        assert c.get(url, headers=auth).status_code == 404


def test_module_range():
    """Дефис диапазона в ТМ не меняет номер позиции и привязку к ТКП."""
    from application.autofill import split_stamp

    assert split_stamp("ЕТ0400-123.22.17-ТМ4-12") == ["ЕТ0400-123.22.17", "ТМ4-12"]


def test_view_axes(monkeypatch):
    """Соседняя проекция не подменяет ширину высотой, отметка оставляет выбор открытым."""
    from types import SimpleNamespace

    from domain.observations import dimensions
    from infrastructure import views

    page = SimpleNamespace(rect=SimpleNamespace(width=1191, height=842), get_cdrawings=lambda: [])
    words = [
        ([215, 25, 228, 34], "Вид"),
        ([230, 25, 276, 34], "спереди"),
        ([817, 25, 830, 34], "Вид"),
        ([832, 25, 841, 34], "Б"),
        ([220, 442, 233, 452], "Вид"),
        ([235, 442, 243, 452], "А"),
        ([280, 399, 301, 407], "1551"),
        ([799, 398, 826, 407], "990"),
        ([945, 72, 970, 81], "+1.275"),
        ([945, 379, 970, 388], "+0.040"),
    ]
    segments = [
        dict(tint="neutral", axis="h", length=240, box=[x, 409, x + 240, 409]) for x in [166, 700]
    ]
    monkeypatch.setattr(views, "lines", lambda *_: segments)
    measures = views.measure_views(page, words)
    doc = dict(
        id="t",
        pages=[dict(sheet="3")],
        revision="РД",
        dimensions=[dict(v, page=1) for group in measures.values() for v in group],
    )
    values = dimensions(doc)
    assert values["length"]["value"] == "1600" and values["width"]["value"] == "1000"
    assert (
        values["height"]["status"] == "review" and values["height"]["options"][0]["value"] == "1300"
    )


def test_protected_and_limited(tmp_path):
    """Защищённый PDF и превышение бюджета страниц получают разные ошибки."""
    import pymupdf as pdf

    with pdf.open(stream=sketch(), filetype="pdf") as source:
        protected = tmp_path / "protected.pdf"
        data = tmp_path / "normal.pdf"
        source.save(
            protected, encryption=pdf.PDF_ENCRYPT_AES_256, user_pw="test", owner_pw="test-owner"
        )
        source.save(data)
    with pytest.raises(PermissionError):
        analyze_pdf(protected, 3)
    with pytest.raises(OverflowError):
        analyze_pdf(data, 1)


def test_change_sheet_range():
    """Проверяет извлечение явных диапазонов изменённых листов из разрешения."""
    import re

    from infrastructure.documents import affected_sheets

    text = "2 7-11 Изменены опоры"
    assert affected_sheets(text, re.match(r"(\d+) (\d+-\d+)", text)) == [7, 8, 9, 10, 11]
