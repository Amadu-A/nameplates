"""Проверка работающего сервиса и выгрузок на синтетических данных в Chrome."""

import argparse
import io
import re
from pathlib import Path
from urllib.parse import urlsplit

import pymupdf
from docx import Document
from docx.shared import Mm
from playwright.sync_api import expect, sync_playwright

OUT = Path(__file__).parent / "artifacts" / "studio"


def sample():
    """Вымышленный образец с извлекаемыми реквизитами, без реальных фамилий и адресов."""
    doc = Document()
    doc.sections[0].page_width, doc.sections[0].page_height = Mm(210), Mm(297)
    for line in [
        "Обозначение: УЧ-02-ТМ",
        "Объект: Учебный корпус",
        "Этап: Этап 1",
        "Вид документации: Проектная документация",
        "Раздел: Тепловой пункт",
        "Том: 2",
        "Организация: Учебная организация",
        "СРО: УЧ-002",
        "Разработал: Исполнитель",
        "Проверил: Проверяющий",
        "Рук. гр.: Руководитель",
        "Н. контр.: Контроль",
        "ГИП: Инженер",
        "Дата: 23.12.2026",
        "Согласовано: Проектировщик",
        "Согласующая организация: Учебный заказчик",
        "Дата согласования: 23.12.26",
    ]:
        doc.add_paragraph(line)
    doc.add_page_break()
    doc.add_heading("1. Устройство.", 1)
    doc.add_paragraph("Подача через ввод Ду150. Нагрузка 80%.")
    f = io.BytesIO()
    doc.save(f)
    return dict(
        name="Образец.docx",
        mimeType="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        buffer=f.getvalue(),
    )


def check_card_headings(page):
    """Проверяет фирменные заголовки этапов и совпадение боковых с подсказкой загрузки."""

    def styles(selector):
        """Читает вычисленные стили, в том числе у скрытых до выдачи карточек."""
        return page.locator(selector).evaluate_all(
            """els => els.map(el => {
              const s = getComputedStyle(el);
              const family = s.fontFamily.split(',')[0].replaceAll('"', '');
              return [family, s.fontSize, s.fontWeight, s.textTransform, s.letterSpacing];
            })"""
        )

    reference = styles(".drop-row b")
    assert reference == [["Segoe UI", "15px", "700", "none", "normal"]]
    assert styles("#view-docs aside .card > h2") == reference * 3
    main = ["TekturTight", "19px", "700", "none", "normal"]
    assert styles("#view-docs .layout > div > .card > h2") == [main] * 6
    assert page.evaluate(
        """async () => {
          await document.fonts.ready;
          return [...document.fonts].some(f => f.family === 'TekturTight'
            && f.weight === '700' && f.status === 'loaded');
        }"""
    )
    assert (
        page.locator(".stepnum").evaluate_all(
            "els => els.map(el => [el.offsetWidth, el.offsetHeight])"
        )
        == [[26, 26]] * 4
    )
    expect(page.locator(".profile-nt .sp-h1")).to_have_css("font-family", re.compile("TekturTight"))


def check(base, channel):
    """Переключение, отмена, реальная правка, повторная сборка и стабильность файлов."""
    OUT.mkdir(exist_ok=True, parents=True)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel=channel or None)
        page = browser.new_page(viewport={"width": 1460, "height": 1080})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on(
            "request",
            lambda req: (
                errors.append("внешний запрос")
                if req.url.startswith("http") and urlsplit(req.url).netloc != urlsplit(base).netloc
                else None
            ),
        )
        p = page.locator
        page.goto(base, wait_until="networkidle")
        p("#designation").fill("Сохранить при переключении")
        p("#tab-shields").press("ArrowRight")
        expect(p("#view-docs")).to_be_visible()
        check_card_headings(page)
        assert (
            p(".topbar").evaluate("el=>getComputedStyle(el).backgroundColor") == "rgb(51, 51, 51)"
        )
        page.screenshot(path=OUT / "upload.png", full_page=True)
        for profile in ["gost", "nt", "nt", "gost"]:
            p("#prof-" + profile).click()
        p("#document-files").set_input_files(sample())
        expect(p("#btn-run")).to_be_enabled(timeout=60000)
        expect(p("[data-record=code]")).to_have_value("УЧ-02-ТМ")
        expect(p(".req.miss")).to_have_count(0)
        values = p("[data-record]").evaluate_all(
            "nodes=>Object.fromEntries(nodes.map(n=>[n.dataset.record,n.value]))"
        )
        p("#tab-shields").click()
        expect(p("#designation")).to_have_value("Сохранить при переключении")
        p("#tab-docs").click()
        p("#pdf-opt").uncheck()
        p("#btn-run").click()
        expect(p("#preview")).to_be_visible(timeout=90000)
        expect(p("#accept")).to_be_enabled()
        p("#accept").click()
        expect(p("#downloads .rescard")).to_have_count(2)
        p("#pdf-opt").check()
        expect(p("#output")).to_be_hidden()
        p("#btn-run").click()
        expect(p("#preview")).to_be_visible(timeout=90000)
        p("#page-select").select_option("2")
        p('#sheet-area [aria-label="Изменить · Заголовок"]').first.click(timeout=10000)
        p("#edit-value").fill("1 Изменённый заголовок")
        p("#apply-edit").click()
        expect(p("#preview")).to_be_visible(timeout=90000)
        expect(p("#accept")).to_be_enabled()
        p("#zoom-in").click()
        expect(p("#zoom-label")).to_have_text("125%")
        page.screenshot(path=OUT / "preview.png")
        p("#accept").click()
        expect(p("#downloads .rescard")).to_have_count(3)
        page.screenshot(path=OUT / "result.png")
        for idx, ext in enumerate(["docx", "pdf", "html", "docx"]):
            with page.expect_download() as grab:
                p("#downloads .btn-primary").nth(idx % 3).click()
            data = grab.value.path().read_bytes()
            target = OUT / ("result." + ext)
            if idx == 3:
                assert data == target.read_bytes()
            else:
                target.write_bytes(data)
        assert "Изменённый заголовок" in Document(OUT / "result.docx").element.xml
        html = (OUT / "result.html").read_text(encoding="utf-8")
        assert "РУЧН-" in html and "Изменённый заголовок" in html and "1 Устройство" in html
        with pymupdf.open(OUT / "result.pdf") as doc:
            assert any("Изменённый заголовок" in name for level, name, n in doc.get_toc())
            assert doc[1].get_links()[0]["page"] == len(doc) - 1
            assert re.search("Изменённый заголовок", doc[-1].get_text(), re.I)
        p("#downloads .btn-ghost").last.click()
        expect(p("#protocol-window")).to_be_visible()
        p("#close-report").click()
        p("#discard").click()
        with pymupdf.open() as mixed:
            text = mixed.new_page()
            text.insert_text((50, 80), "1 Heating system")
            text.insert_text((50, 130), "Control group 01")
            drawing = mixed.new_page(width=842, height=595)
            drawing.draw_rect((25, 25, 820, 570))
            drawing.draw_line((50, 80), (330, 80))
            drawing.insert_text((50, 70), "Drawing")
            fixture = dict(name="Mixed.pdf", mimeType="application/pdf", buffer=mixed.tobytes())
        p("#document-files").set_input_files(fixture)
        expect(p("#btn-run")).to_be_enabled(timeout=60000)
        p("#mapping > details").evaluate("el=>el.open=true")
        p("#mapping select[aria-label^=Назначение]").nth(1).select_option("drawing")
        for key, value in values.items():
            if value:
                p(f"[data-record={key}]").fill(value)
        p("#btn-run").click()
        expect(p("#preview")).to_be_visible(timeout=90000)
        expect(p("#accept")).to_be_enabled()
        p("#accept").click()
        with page.expect_download() as grab:
            p("#downloads .btn-primary").nth(1).click()
        with pymupdf.open(grab.value.path(), filetype="pdf") as doc:
            assert len(doc) == 6
            assert "Содержание тома" in doc[1].get_text()
            assert [v["page"] + 1 for v in doc[1].get_links()] == [4, 5, 6]
            assert [v["page"] + 1 for v in doc[2].get_links()] == [4]
            assert "HEATING SYSTEM" in doc[3].get_text().upper()
            assert "Drawing" in doc[5].get_text()
        p("#discard").click()
        p("#document-files").set_input_files(sample())
        p("#discard").click()
        expect(p("#btn-run")).to_be_disabled()
        page.set_viewport_size({"width": 390, "height": 860})
        check_card_headings(page)
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert not errors, errors
        browser.close()


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--url", required=True)
    cli.add_argument("--channel", default="chrome")
    args = cli.parse_args()
    check(args.url, args.channel)
    print("Studio browser OK")
