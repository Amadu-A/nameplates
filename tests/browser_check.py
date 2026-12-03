"""Проверка редактора и автономного SVG в настоящем headless-браузере."""

import argparse
import json
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]


def check(url, channel):
    """Проверяет изменение данных, перемещение строк, диагностику, экспорт и загрузку файлов."""
    artifacts = ROOT / "tests" / "artifacts"
    artifacts.mkdir(exist_ok=True)
    with sync_playwright() as runtime:
        browser = runtime.chromium.launch(channel=channel or None, headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 1000}, accept_downloads=True)
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(url)
        expect(page.locator("[data-preview]")).to_be_visible()
        expect(page.locator("[data-dimensions]")).to_have_text("Шильд 200 × 150 мм")
        expect(page.locator("[data-download]")).to_be_enabled()
        page.screenshot(path=str(artifacts / "editor.png"), full_page=True)
        # Изменение сразу запрещает скачивание, до завершения повторного запроса.
        page.locator("#designation").fill("ВКП-ТЕСТ")
        expect(page.locator("[data-download]")).to_be_disabled()
        expect(page.locator("[data-preview]")).to_be_hidden()
        expect(page.locator("[data-download]")).to_be_enabled()
        with page.expect_download() as downloaded:
            page.locator("[data-pdf]").click()
        assert "VKP-TEST_200x150.pdf" in downloaded.value.suggested_filename
        with page.expect_download() as downloaded:
            page.locator("[data-dxf]").click()
        assert downloaded.value.suggested_filename.endswith("_200x150.dxf")
        rows = page.locator("[data-parameter-id]")
        first_id = rows.first.get_attribute("data-parameter-id")
        rows.first.locator('[data-row-action="down"]').click()
        assert rows.nth(1).get_attribute("data-parameter-id") == first_id
        expect(page.locator("[data-download]")).to_be_enabled()
        page.locator("[data-add]").click()
        assert rows.count() == 13
        rows.last.locator('[data-row-action="remove"]').click()
        expect(page.locator("[data-download]")).to_be_enabled()
        page.locator("[data-width]").fill("100")
        expect(page.locator("[data-status]")).to_contain_text("Последняя строка")
        expect(page.locator("[data-download]")).to_be_disabled()
        expect(page.locator("[data-preview]")).to_be_hidden()
        expect(page.locator("[data-report-download]")).to_be_enabled()
        page.locator("[data-reset]").click()
        expect(page.locator("[data-preview]")).to_be_visible()
        expect(page.locator("#designation")).to_have_value("ВКП-1-1-16-Н-01")
        requests = []
        page.on("request", lambda request: requests.append(request.url))
        page.locator("[data-files]").set_input_files(
            {"name": "passport.txt", "mimeType": "text/plain", "buffer": b"test"}
        )
        expect(page.locator("[data-status]")).to_contain_text("Файлы не отправлены")
        assert not requests
        # Самостоятельный SVG загружается с диска с запретом внешних HTTP-запросов.
        standalone = browser.new_page(viewport={"width": 1000, "height": 800})
        standalone.route("http://**/*", lambda route: route.abort())
        standalone.route("https://**/*", lambda route: route.abort())
        standalone.goto((ROOT / "examples" / "plate-200.svg").as_uri())
        standalone.evaluate("document.fonts.ready")
        families = standalone.evaluate(
            "[...document.fonts].map(f=>({family:f.family,status:f.status}))"
        )
        assert len(families) == 2 and all(f["status"] == "loaded" for f in families)
        standalone.screenshot(path=str(artifacts / "standalone-svg.png"))
        assert not errors, errors
        (artifacts / "browser-result.json").write_text(
            json.dumps(
                {"editor": "passed", "standalone_fonts": families, "errors": errors},
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        browser.close()


def main():
    """Запускает временный локальный сервер, если адрес не передан явно."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--url")
    parser.add_argument("--channel", default="")
    args = parser.parse_args()
    process = None
    try:
        url = args.url
        if not url:
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                port = sock.getsockname()[1]
            process = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "uvicorn",
                    "app:app",
                    "--host",
                    "127.0.0.1",
                    "--port",
                    str(port),
                    "--no-access-log",
                ],
                cwd=ROOT,
            )
            url = f"http://127.0.0.1:{port}"
            for _ in range(100):
                try:
                    with urllib.request.urlopen(url + "/health", timeout=1):
                        break
                except OSError:
                    time.sleep(0.1)
            else:
                raise RuntimeError("Локальный сервер не запустился.")
        check(url, args.channel)
        print("Browser checks passed")
    finally:
        if process:
            process.terminate()
            process.wait(timeout=10)


if __name__ == "__main__":
    main()
