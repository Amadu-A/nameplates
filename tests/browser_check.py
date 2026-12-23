"""Сквозная проверка редактора на обычном HTTP по сетевому IP."""

import argparse
import json
import socket
import subprocess
import sys
import time
import urllib.request
import xml.etree.ElementTree as ET
from contextlib import suppress
from pathlib import Path

import ezdxf
from drawing_fixture import sketch
from playwright.sync_api import Error, expect, sync_playwright
from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[1]
ARTIFACTS = ROOT / "tests" / "artifacts"
NS = {"s": "http://www.w3.org/2000/svg"}


def check_template_retry(browser, url, errors):
    """Проверяет отказ сети, поломанный шаблон и повторную загрузку без reload."""
    page = browser.new_page()
    page.on("pageerror", lambda error: errors.append(str(error)))
    responses = iter([None, {"limits": {"text": 20, "parameters": 2}, "parameters": [None]}])

    def fail_then_recover(route):
        """Подменяет два ответа и пропускает третий запрос к серверу."""
        reply = next(responses, False)
        if reply is None:
            route.abort()
        elif reply is False:
            route.continue_()
        else:
            route.fulfill(json=reply)

    page.route("**/api/template", fail_then_recover)
    page.goto(url)
    for _ in range(2):
        expect(page.locator("[data-status]")).to_contain_text("Не удалось загрузить пример")
        expect(page.locator("[data-parameters] > *")).to_have_count(0)
        for hook in ("width", "add", "reset", "refresh", "download", "print"):
            expect(page.locator(f"[data-{hook}]")).to_be_disabled()
        page.locator("[data-retry]").click()
    expect(page.locator("[data-preview]")).to_be_visible()
    expect(page.locator("[data-parameters] > *")).to_have_count(12)
    page.close()


def check_downloads(page, expected):
    """Открывает SVG, PDF и DXF, фактически скачанные через кнопки редактора."""
    preview_xml = page.locator("[data-preview]").evaluate(
        "async image => await (await fetch(image.src)).text()"
    )
    files = {}
    for hook, extension in (("download", "svg"), ("pdf", "pdf"), ("dxf", "dxf")):
        with page.expect_download() as downloaded:
            page.locator(f"[data-{hook}]").click()
        file = downloaded.value
        assert file.suggested_filename == f"NEOTERM_VKP-AKT_100x75.{extension}"
        path = ARTIFACTS / file.suggested_filename
        file.save_as(path)
        assert path.stat().st_size > 0
        files[extension] = path

    svg = files["svg"].read_text(encoding="utf-8")
    assert svg == preview_xml
    root = ET.fromstring(svg)
    assert root.attrib["viewBox"] == "0 0 100 75"
    assert root.attrib["width"] == "100mm" and root.attrib["height"] == "75mm"
    assert "EuropeCond" in svg and "Segoe UI Semibold" in svg
    assert expected <= {"".join(node.itertext()) for node in root.findall("s:text", NS)}

    pdf = PdfReader(files["pdf"])
    assert len(pdf.pages) == 1
    sheet = pdf.pages[0]
    assert abs(float(sheet.mediabox.width) - 100 * 72 / 25.4) < 0.02
    assert abs(float(sheet.mediabox.height) - 75 * 72 / 25.4) < 0.02
    assert all(text in sheet.extract_text() for text in expected)
    fonts = " ".join(
        str(f.get_object()["/BaseFont"]) for f in sheet["/Resources"]["/Font"].values()
    )
    assert "EuropeCond" in fonts and "SegoeUISemibold" in fonts

    drawing = ezdxf.readfile(files["dxf"])
    assert drawing.units == 4 and not drawing.audit().has_errors
    assert expected <= {entity.dxf.text for entity in drawing.modelspace().query("TEXT")}
    assert "EuropeCond" in drawing.styles and "Segoe_UI_Semibold" in drawing.styles
    centers = {tuple(entity.dxf.center)[:2] for entity in drawing.modelspace().query("CIRCLE")}
    assert centers == {(4, 4), (96, 4), (4, 71), (96, 71)}


def check_print(page):
    """Вызывает подготовку и проверяет страницу, которую печатает Chromium."""
    page.locator("[data-print]").click()
    expect(page.locator("html")).to_have_attribute("data-prints", "1")
    image = page.locator("[data-print-sheet] img")
    assert image.evaluate("img => [img.style.width, img.style.height]") == ["100mm", "75mm"]
    printed = ARTIFACTS / "browser-print-100.pdf"
    page.pdf(path=printed, prefer_css_page_size=True, print_background=True)
    pdf = PdfReader(printed)
    assert len(pdf.pages) == 1
    sheet = pdf.pages[0]
    assert abs(float(sheet.mediabox.width) - 100 * 72 / 25.4) < 1
    assert abs(float(sheet.mediabox.height) - 75 * 72 / 25.4) < 1
    assert len(sheet.get_contents().get_data()) > 100


def check_editor(browser, url, errors):
    """Проходит повседневный рабочий сценарий, включая ошибки и восстановление."""
    page = browser.new_page(viewport={"width": 1320, "height": 1060}, accept_downloads=True)
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.add_init_script(
        "window.prints = 0; window.print = () => document.documentElement.dataset.prints = ++window.prints;"
    )
    page.goto(url)
    assert page.evaluate("!isSecureContext && typeof crypto.randomUUID === 'undefined'")
    catalog = json.loads((ROOT / "catalog.json").read_text(encoding="utf-8"))
    rows = page.locator("[data-parameter-id]")
    preview = page.locator("[data-preview]")
    status = page.locator("[data-status]")
    download = page.locator("[data-download]")
    expect(preview).to_be_visible()
    expect(rows).to_have_count(12)
    expect(page.locator("[data-dimensions]")).to_have_text("200 × 150 мм")
    expect(page.locator("[data-height]")).to_have_value("150")
    for selector, index in (
        ("#designation", 0),
        ("#description", 1),
        ("#phone", 14),
        ("#website", 15),
    ):
        expect(page.locator(selector)).to_have_value(catalog[index][1])
    for index, (label, value) in enumerate(catalog[2:14]):
        expect(rows.nth(index).locator("[data-param-label]")).to_have_value(label)
        expect(rows.nth(index).locator("[data-param-value]")).to_have_value(value)
    expect(rows.nth(10).locator("[data-param-value]")).to_have_attribute("readonly", "")
    assert page.locator("#plates input[type=file][multiple]").count() == 1
    assert page.locator("#view-docs input[type=file][multiple]").count() == 1
    expect(page.locator("[data-upload]")).to_be_enabled()
    assert "NEO-" not in page.locator("body").inner_text()
    page.screenshot(path=ARTIFACTS / "editor.png", full_page=True)
    page.locator("[data-zoom]").click()
    expect(page.locator("[data-zoom-dialog]")).to_be_visible()
    page.keyboard.press("Escape")
    expect(page.locator("[data-zoom-dialog]")).to_be_hidden()

    first = rows.first
    first_id = first.get_attribute("data-parameter-id")
    first.locator("[data-param-label]").fill("Заказ")
    first.locator("[data-param-value]").fill("ЗН00-000016")
    expect(download).to_be_disabled()
    expect(preview).to_be_hidden()
    expect(download).to_be_enabled()
    first.locator("[data-row-action=down]").click()
    expect(rows.nth(1)).to_have_attribute("data-parameter-id", first_id)
    page.locator("[data-add]").click()
    expect(rows).to_have_count(13)
    ids = page.locator("[id]").evaluate_all("nodes => nodes.map(node => node.id)")
    assert len(ids) == len(set(ids))
    rows.last.locator("[data-row-action=remove]").click()
    expect(rows).to_have_count(12)
    page.locator("[data-reset]").click()
    expect(rows.first.locator("[data-param-value]")).to_have_value(catalog[2][1])
    expect(download).to_be_enabled()

    page.locator("[data-width]").fill("-1")
    expect(status).to_contain_text("Введите ширину больше нуля")
    expect(download).to_be_disabled()
    page.locator("[data-width]").fill("1e308")
    expect(status).to_contain_text("технический предел")
    page.locator("[data-width]").fill("100")
    expect(page.locator("[data-calculation]")).to_contain_text("Последняя строка")
    expect(page.locator("[data-height]")).to_have_value("75")
    expect(download).to_be_disabled()
    expect(preview).to_be_hidden()
    with page.expect_download() as downloaded:
        page.locator("[data-report-download]").click()
    report = json.loads(downloaded.value.path().read_text(encoding="utf-8"))
    assert not report["valid"] and report["geometry"]["W"] == 100

    while rows.count() > 2:
        rows.last.locator("[data-row-action=remove]").click()
    page.locator("#description").fill("")
    expect(status).to_contain_text("Заполните обозначение")
    expect(download).to_be_disabled()
    page.locator("#description").fill("Емкость")
    rows.first.locator("[data-param-value]").fill("Ж" * 200)
    expect(page.locator("[data-calculation]")).to_contain_text("слишком мало места")
    expect(download).to_be_disabled()
    rows.first.locator("[data-param-value]").fill(catalog[2][1])
    expect(download).to_be_enabled()

    page.route("**/api/layout", lambda route: route.abort(), times=1)
    page.locator("#designation").fill("ВКП-СБОЙ")
    expect(status).to_contain_text("Не удалось сформировать макет")
    expect(download).to_be_disabled()
    page.locator("[data-refresh]").dblclick()
    expect(download).to_be_enabled()

    delayed = []
    page.route("**/api/layout", lambda route: delayed.append(route), times=1)
    page.locator("#designation").fill("ВКП-СТАРЫЙ")
    with page.expect_request("**/api/layout"):
        page.locator("[data-refresh]").click()
    page.locator("#designation").fill("ВКП-АКТ")
    expect(download).to_be_enabled()
    assert delayed
    with suppress(Error):
        delayed[0].fulfill(status=500, body="Поздняя ошибка")
    expect(status).to_have_text("✓ Макет готов")

    page.route("**/api/export/pdf", lambda route: route.fulfill(status=503), times=1)
    page.locator("[data-pdf]").click()
    expect(status).to_contain_text("Не удалось скачать файл")
    expect(page.locator("[data-pdf]")).to_be_enabled()
    expected = {"ВКП-АКТ", "Емкость", *(text for pair in catalog[2:4] for text in pair)}
    check_downloads(page, expected)
    check_print(page)
    page.set_viewport_size({"width": 390, "height": 844})
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert "NEO-" not in page.locator("body").inner_text()
    page.close()


def check_import(browser, url, errors):
    """Проверяет автоматическое открытие узла, возврат к форме и настоящий drop по HTTP."""
    page = browser.new_page(viewport={"width": 1050, "height": 680})
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(url)
    expect(page.locator("[data-upload]")).to_be_enabled()
    page.locator("#website").fill("manual.local")
    page.locator("[data-add]").click()
    ids = page.locator("[data-parameter-id]").evaluate_all(
        "rows=>rows.map(x=>x.dataset.parameterId)"
    )
    data = sketch(reverse=True, rotation=True)
    file = {"name": "модуль.pdf", "mimeType": "application/pdf", "buffer": data}
    with page.expect_file_chooser() as picker:
        page.locator("[data-upload]").click()
    picker.value.set_files(file)
    expect(page.locator("#designation")).to_have_value("Нео-Терм АТП/КУ.77.9.А-5555", timeout=60000)
    expect(page.locator("[data-status]")).to_contain_text("Черновик")
    expect(page.locator("[data-preview]")).to_be_visible()
    expect(page.locator("[data-download]")).to_be_disabled()
    expect(page.locator("[data-parameter-id=heat_load] [data-param-value]")).to_have_value("8,926")
    expect(page.locator("[data-parameter-id=heat_load] [data-param-label]")).to_have_value(
        "Тепловая нагрузка, МВт"
    )
    page.locator("[data-source=temperatures]").click()
    expect(page.locator("[data-proof] img")).to_be_visible(timeout=30000)
    page.locator("[data-manual]").click()
    expect(page.locator("#website")).to_have_value("manual.local")
    assert (
        page.locator("[data-parameter-id]").evaluate_all("rows=>rows.map(x=>x.dataset.parameterId)")
        == ids
    )
    page.locator("[data-reset]").click()
    from base64 import b64encode

    ok = page.evaluate(
        """value=>{
      const transfer=new DataTransfer();
      transfer.items.add(new File([Uint8Array.from(atob(value),c=>c.charCodeAt(0))],'узел.pdf'));
      return !document.querySelector('[data-drop]').dispatchEvent(new DragEvent('drop',
        {bubbles:true,cancelable:true,dataTransfer:transfer}));
    }""",
        b64encode(data).decode(),
    )
    assert ok
    expect(page.locator("[data-back]")).to_be_visible(timeout=60000)
    page.locator("[data-undo]").click()
    expect(page.locator("[data-upload]")).to_be_enabled()
    # У первого комплекта нет карточек. При добавлении РД единственный узел должен открыться.
    page.locator("[data-files]").set_input_files(
        {"name": "нечитаемый.pdf", "mimeType": "application/pdf", "buffer": b"broken"}
    )
    expect(page.locator("[data-project]")).to_contain_text("не найдена", timeout=60000)
    page.locator("[data-files]").set_input_files(file)
    expect(page.locator("#designation")).to_have_value("Нео-Терм АТП/КУ.77.9.А-5555", timeout=60000)
    expect(page.locator("[data-project]")).to_contain_text("Пропущено документов")
    page.close()


def check_context(browser, url, errors):
    """Проверяет блокировку четырёх действий на реальной форме при смене границы ВАП."""
    page = browser.new_page(viewport={"width": 1280, "height": 900})
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(url)
    locate = page.locator
    scope = locate('select[aria-label="Граница изделия"]')
    load = locate("[data-parameter-id=heat_load] [data-param-value]")
    proof = locate("[data-proof]")

    def exports(enabled):
        """Дожидается расчёта, исключая кратковременную блокировку во время обновления."""
        expect(locate("[data-preview]")).to_be_visible()
        expect(locate("[data-status]")).to_contain_text("Черновик")
        for key in ("download", "pdf", "dxf", "print"):
            control = expect(locate(f"[data-{key}]"))
            if enabled:
                control.to_be_enabled()
            else:
                control.to_be_disabled()

    def confirm_titles(pending="heat_load"):
        """Отделяет блокировку ручной величины от сверки заголовка изделия."""
        for key in ("designation", "description"):
            locate(f"[data-source={key}]").click()
            proof.get_by_role("button", name="Подтвердить", exact=True).click()
        expect(locate(".source--check")).to_have_count(1)
        expect(locate(f'[data-source="{pending}"]')).to_have_text("Проверить")

    expect(locate("[data-upload]")).to_be_enabled()
    locate("[data-files]").set_input_files(
        {"name": "группа.pdf", "mimeType": "application/pdf", "buffer": sketch(vessels=True)}
    )
    expect(scope).to_be_visible(timeout=60000)
    scope.select_option(label="Группа ВАП")
    load.fill("0,731")
    scope.select_option(label="Одна ёмкость")
    confirm_titles()
    expect(load).to_have_value("0,731")
    exports(False)
    locate("[data-source=heat_load]").click()
    expect(proof).to_contain_text("0,731")
    expect(proof.locator("[data-resolve=accept]")).to_have_count(0)
    proof.locator("[data-resolve=keep]").click()
    expect(load).to_have_value("0,731")
    exports(True)
    load.fill("0,48")
    scope.select_option(label="Группа ВАП")
    locate("[data-parameter-id=inlet_dn] [data-param-value]").fill("65")
    confirm_titles()
    expect(proof).to_contain_text("0,48")
    expect(proof).to_contain_text("8,926 МВт")
    exports(False)
    load.fill("0,49")
    expect(proof).to_contain_text("0,48")
    expect(proof).to_contain_text("0,49")
    exports(False)
    proof.locator("[data-resolve=accept]").click()
    expect(load).to_have_value("8,926")
    exports(False)  # Общий черновик не выпускается даже после проверки.
    expect(locate("[data-status]")).to_contain_text("Группа ВАП")
    scope.select_option(label="Одна ёмкость")
    confirm_titles("inlet_dn")
    exports(False)
    proof.locator("[data-resolve=clear]").click()
    expect(locate("[data-parameter-id=inlet_dn] [data-param-value]")).to_have_value("")
    exports(True)
    locate("[data-reset]").click()
    page.close()


def check(url, channel):
    """Проверяет обычный HTTP и сохранённый SVG с сетевыми запросами под запретом."""
    ARTIFACTS.mkdir(exist_ok=True)
    with sync_playwright() as runtime:
        browser = runtime.chromium.launch(channel=channel or None, headless=True)
        errors = []
        check_template_retry(browser, url, errors)
        check_editor(browser, url, errors)
        check_import(browser, url, errors)
        check_context(browser, url, errors)
        standalone = browser.new_page(viewport={"width": 1000, "height": 800})
        standalone.route("http://**/*", lambda route: route.abort())
        standalone.route("https://**/*", lambda route: route.abort())
        standalone.goto((ROOT / "examples" / "plate-200.svg").as_uri())
        standalone.evaluate("document.fonts.ready")
        families = standalone.evaluate(
            "[...document.fonts].map(f=>({family:f.family,status:f.status}))"
        )
        assert len(families) == 2 and all(f["status"] == "loaded" for f in families)
        standalone.screenshot(path=ARTIFACTS / "standalone-svg.png")
        assert not errors, errors
        result = {
            "url": url,
            "secure_context": False,
            "random_uuid": False,
            "editor": "passed",
            "standalone_fonts": families,
            "errors": errors,
        }
        (ARTIFACTS / "browser-result.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        browser.close()


def network_address():
    """Находит адрес сетевого интерфейса. UDP connect не отправляет пакетов."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.connect(("192.0.2.1", 80))
        return sock.getsockname()[0]


def main():
    """Поднимает тестовый сервер на сетевом адресе или проверяет указанный экземпляр."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--url")
    parser.add_argument("--bind", help="IP сетевого интерфейса для тестового сервера")
    parser.add_argument("--channel", default="")
    args = parser.parse_args()
    process = None
    try:
        url = args.url
        if not url:
            address = args.bind or network_address()
            with socket.socket() as sock:
                sock.bind((address, 0))
                port = sock.getsockname()[1]
            process = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "uvicorn",
                    "app:app",
                    "--host",
                    address,
                    "--port",
                    str(port),
                    "--no-access-log",
                ],
                cwd=ROOT,
            )
            url = f"http://{address}:{port}"
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            for _ in range(100):
                try:
                    with opener.open(url + "/health", timeout=1):
                        break
                except OSError:
                    time.sleep(0.1)
            else:
                raise RuntimeError("Тестовый сервер не запустился.")
        check(url, args.channel)
        print(f"Browser checks passed on {url} (insecure HTTP)")
    finally:
        if process:
            process.terminate()
            process.wait(timeout=10)


if __name__ == "__main__":
    main()
