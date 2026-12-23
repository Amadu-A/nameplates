"""Полный цикл выпуска учебных комплектов и проверки архивов."""

import argparse
import json
from pathlib import Path
from zipfile import ZipFile

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]


def check(base, channel, out):
    """Проверяет весь цикл обработки и целостность скачанных файлов."""
    out.mkdir(exist_ok=True, parents=True)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel=channel or None)
        page = browser.new_page(viewport={"width": 1500, "height": 1080})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on(
            "request",
            lambda r: (
                errors.append("внешний запрос")
                if r.url.startswith("http") and not r.url.startswith(base + "/")
                else None
            ),
        )
        page.set_default_timeout(12000)
        p = page.locator
        for count, fmt in [(2, "svg"), (6, "pdf"), (20, "dxf")]:
            page.goto(base, wait_until="networkidle")
            obj = json.loads((ROOT / "examples/supply.example.json").read_text(encoding="utf-8"))
            pos = obj["contracts"][0]["positions"][0]
            pos.update(quantity=count, serials=[str(i + 1).zfill(4) for i in range(count)])
            if count == 2:
                page.evaluate(
                    """text=>{
                 const box=new DataTransfer();
                 box.items.add(new File([text],'supply.json',{type:'application/json'}));
                 window.dispatchEvent(new DragEvent('drop',{dataTransfer:box}));
                }""",
                    json.dumps(obj),
                )
            else:
                p("[data-files]").set_input_files(
                    dict(
                        name="supply.json",
                        mimeType="application/json",
                        buffer=json.dumps(obj).encode(),
                    )
                )
            expect(p(".supply > summary")).to_contain_text("позиций 2")
            p(".supply > summary").click()
            p(".supply details summary").first.click()
            page.get_by_text("Создать карточки", exact=True).first.click()
            serial = p('[data-parameter-id="serial"] [data-param-value]')
            expect(serial).to_have_value("0001")
            if count == 2:
                serial.fill("0002")
                expect(p("[data-download]")).to_be_disabled()
                expect(p("[data-supply]")).to_contain_text("повторяется")
                serial.fill("0001")
                expect(p("[data-download]")).to_be_enabled()
            p('select[aria-label="Формат архива"]').select_option(fmt)
            with page.expect_download(timeout=90000) as grab:
                page.get_by_text("Скачать отмеченные шильды ZIP", exact=True).click()
            target = out / f"{count}-{fmt}.zip"
            grab.value.save_as(target)
            with ZipFile(target) as z:
                assert z.testzip() is None
                names = [n for n in z.namelist() if n.endswith("." + fmt)]
                assert len(set(names)) == count
                assert len(z.read("Состав.txt").decode().splitlines()) == count + 1
                for i, n in enumerate(names):
                    assert f"_{i + 1:04}_" in n and len(z.read(n)) > 200
                    if fmt == "pdf":
                        assert z.read(n).startswith(b"%PDF-")
            print(count, fmt, "OK", flush=True)
            if count == 2:
                page.evaluate("document.querySelector('.editor__result').scrollTop=0")
                page.screenshot(path=out / "supply-preview.png", full_page=True)
                p(".supply > summary").scroll_into_view_if_needed()
                page.screenshot(path=out / "supply.png", full_page=True)
                page.set_viewport_size({"width": 390, "height": 844})
                assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
                page.screenshot(path=out / "supply-mobile.png", full_page=True)
                page.set_viewport_size({"width": 1500, "height": 1080})
        assert not errors, errors
        browser.close()


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--url", required=True)
    cli.add_argument("--channel", default="chrome")
    cli.add_argument("--out", type=Path, default=ROOT / "tests/artifacts/supply")
    a = cli.parse_args()
    check(a.url, a.channel, a.out)
