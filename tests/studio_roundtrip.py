"""Проверка изоляции и фактической печати документов на запущенном стенде."""

import argparse
import io
import time

import httpx
import pymupdf as pdf
from docx import Document
from docx.shared import Mm
from studio_browser import sample

PT = 72 / 25.4


def geometry(page, width, height, stamp):
    """Допуск 0,5 мм покрывает округление твипов, ширину штриха и пиковое отклонение Writer."""

    def close(a, b):
        """Сравнивает координаты в миллиметрах."""
        return abs(a - b) < 0.5

    assert close(page.rect.width / PT, width) and close(page.rect.height / PT, height)
    paths = page.get_drawings()
    assert any(
        all(close(a / PT, b) for a, b in zip(u["rect"], [20, 5, width - 5, height - 5]))
        for u in paths
    )
    xs = [
        r["rect"].x0 / PT
        for r in paths
        if r["rect"].height > 10 * PT and r["rect"].width < 1 and r["rect"].y0 / PT > height - 66
    ]
    assert any(close(a, width - 190) for a in xs)
    assert any(
        close(u["rect"].y0 / PT, height - 5 - stamp) and u["rect"].width > 175 * PT for u in paths
    )


def check(base):
    """Проверяет гонку двух оформлений, откат неудачного запроса и отзыв старой версии."""
    url = base + "/api/documentation"
    data = sample()["buffer"]
    with httpx.Client(timeout=60, trust_env=False) as client:
        job = (
            client.post(url, json={"files": [{"name": "Sample.docx", "size": len(data)}]})
            .raise_for_status()
            .json()
        )
        url += "/" + job["id"]
        assert client.get(url).status_code == 404
        client.headers.update({"X-Document-Key": job["token"]})

        def wait(target):
            """Дожидается готового ответа. В диагностике отсутствуют ключи и адреса заданий."""
            end = time.monotonic() + 120
            while time.monotonic() < end:
                status = client.get(url).raise_for_status().json()
                if status["state"] == target:
                    return status
                assert status["state"] != "error", status["error"]
                time.sleep(0.4)
            raise TimeoutError

        try:
            client.put(url, content=data).raise_for_status()
            meta = wait("ready")["meta"]
            req = dict(
                revision=0,
                gost=True,
                brand=True,
                pdf=True,
                values={item["key"]: item["value"] for item in meta["fields"]},
                units=[dict(id="0", role="text")],
            )
            assert client.post(url + "/format", json=req).status_code == 202
            assert client.post(url + "/format", json=req).status_code == 409
            first = wait("preview")
            assert not first["result"]["blocked"]
            assert client.get(url + "/1/file/docx").status_code == 409
            assert client.get(url + "/1/page/1").content.startswith(b"\x89PNG")
            client.post(url + "/1/accept").raise_for_status()
            old = client.get(url + "/1/file/docx").raise_for_status().content
            doc = Document(io.BytesIO(old))
            for i, stamp in [(1, 40), (2, 40)]:
                t = doc.sections[i].first_page_footer.tables[0]
                assert abs(sum(c.width.mm for c in t.columns) - 185) < 0.15
                assert abs(sum(r.height.mm for r in t.rows) - stamp) < 0.15
            with pdf.open(stream=client.get(url + "/1/file/pdf").content, filetype="pdf") as result:
                for i, h in [(1, 40), (2, 40), (3, 15)]:
                    geometry(result[i], 210, 297, h)
            req["revision"] = 1
            invalid = req | dict(volumes="Недостаточно данных")
            assert client.post(url + "/format", json=invalid).status_code == 202
            status = wait("preview")
            assert status["revision"] == 1 and status["error"] and status["accepted"]
            assert client.get(url + "/1/file/docx").content == old
            req["values"]["code"] = "УЧ-15-ТМ"
            assert client.post(url + "/format", json=req).status_code == 202
            state = wait("preview")
            revision = state["revision"]
            assert revision > 1 and not state["accepted"] and not state["result"]["blocked"]
            assert client.get(url + "/1/file/docx").status_code == 409
            assert client.post(url + "/format", json=req).status_code == 409
            assert client.get(f"{url}/{revision}/file/docx").status_code == 409
            client.post(f"{url}/{revision}/accept").raise_for_status()
            report = client.get(f"{url}/{revision}/file/json").json()
            assert any(
                row["code"].startswith("РУЧН") and row["after"] == "УЧ-15-ТМ"
                for row in report["items"]
            )
            with pdf.open(
                stream=client.get(f"{url}/{revision}/file/pdf").content, filetype="pdf"
            ) as d:
                assert all("УЧ-15-ТМ" in p.get_text() for p in d)
            assert Mm(185).twips == 10488
        finally:
            client.delete(url)
        assert client.get(url).status_code == 404
    print("Версии, геометрия, подтверждение, блокировка, изоляция и очистка проверены.")


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--url", required=True)
    check(cli.parse_args().url)
