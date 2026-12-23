"""Офлайн-подготовка Word, текстовых страниц PDF и печатных листов САПР."""

import ctypes
import io
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from zipfile import ZipFile, is_zipfile

import olefile
import pymupdf as pdf
from docx import Document
from docx.shared import Mm
from lxml import etree

from application.documentation import metadata
from core.settings import ROOT
from domain.documentation import DocumentError, classify, extract
from infrastructure.import_jobs import read, write
from infrastructure.studio_geometry import read_stamp, regions

ASSETS = ROOT / "assets/studio"
PILOT = read(ASSETS / "pilot.json")
PROFILE = read(ASSETS / "profile.json")
PROFILE["layers"] = PILOT["layers"]
MAX_PAGES = 250
MiB = 1024**2


class LocalDirectory:
    """Снимок без сети, пустой до передачи справочника."""

    def __init__(self, data):
        """Сохраняет версию источника."""
        self.version = data["version"]
        self.records = data["records"]

    def find(self, code):
        """Не использует приближённое совпадение."""
        return self.records.get(code, {})


def sandbox(directory):
    """Ограничивает всю группу обработчика, сохраняя локальный сокет LibreOffice."""
    os.environ.update(
        HOME=str(directory), TMPDIR=str(directory), XDG_CACHE_HOME=str(directory / ".cache")
    )
    tempfile.tempdir = str(directory)
    if os.name != "posix":
        return
    import resource

    resource.setrlimit(resource.RLIMIT_FSIZE, (192 * MiB,) * 2)
    resource.setrlimit(resource.RLIMIT_CPU, (360, 360))
    resource.setrlimit(resource.RLIMIT_AS, (3072 * MiB,) * 2)
    lib = ctypes.CDLL("libseccomp.so.2")
    lib.seccomp_init.restype = ctypes.c_void_p
    ctx = ctypes.c_void_p(lib.seccomp_init(0x7FFF0000))

    class Compare(ctypes.Structure):
        """Первый аргумент socket должен обозначать локальное семейство."""

        _fields_ = [
            ("arg", ctypes.c_uint),
            ("op", ctypes.c_int),
            ("a", ctypes.c_uint64),
            ("b", ctypes.c_uint64),
        ]

    if not ctx:
        raise DocumentError("Не удалось изолировать процесс.")
    rule = Compare(0, 1, 1, 0)
    if lib.seccomp_rule_add_array(
        ctx, 0x50001, lib.seccomp_syscall_resolve_name(b"socket"), 1, ctypes.byref(rule)
    ) or lib.seccomp_load(ctx):
        raise DocumentError("Не удалось ограничить сеть.")
    lib.seccomp_release(ctx)


def office(source, out, fmt="pdf"):
    """Каждый проход имеет чистый профиль, запрет макросов и обновления связей."""
    if not shutil.which("soffice"):
        raise DocumentError("Конвертер Word недоступен. Проверьте сборку сервера.")
    with tempfile.TemporaryDirectory() as path:
        profile = Path(path)
        (profile / "user").mkdir()
        (profile / "user/registrymodifications.xcu").write_text(
            """<oor:items xmlns:oor="http://openoffice.org/2001/registry">
<item oor:path="/org.openoffice.Office.Common/Security/Scripting"><prop oor:name="MacroSecurityLevel" oor:op="fuse"><value>3</value></prop></item>
<item oor:path="/org.openoffice.Office.Writer/Content/Update"><prop oor:name="Link" oor:op="fuse"><value>2</value></prop></item></oor:items>""",
            encoding="utf-8",
        )
        options = {
            k: {"type": "boolean", "value": "true"}
            for k in (
                "ExportBookmarks",
                "ExportBookmarksToPDFDestination",
                "ExportLinksRelativeFsys",
                "UseLosslessCompression",
            )
        }
        filt = (
            "pdf:writer_pdf_Export:" + json.dumps(options)
            if fmt == "pdf"
            else "docx:Office Open XML Text"
        )
        target = out / (source.stem + "." + fmt)
        target.unlink(missing_ok=True)
        cmd = [
            "soffice",
            "-env:UserInstallation=" + profile.as_uri(),
            "--headless",
            "--nologo",
            "--nodefault",
            "--norestore",
            "--convert-to",
            filt,
            "--outdir",
            str(out),
            str(source),
        ]
        if subprocess.run(cmd, timeout=120, capture_output=True).returncode or not target.is_file():
            raise DocumentError(
                "LibreOffice не смог преобразовать документ. Проверьте защиту, формат и шрифты."
            )
        return target


def check_word(source, target):
    """Отсекает активные вложения и обезвреживает внешние гиперссылки до рендера."""
    if not is_zipfile(source):
        raise DocumentError("Зашифрованный или повреждённый DOCX. Пришлите открытую копию.")
    notes = []
    with ZipFile(source) as src, ZipFile(target, "w", compression=8) as out:
        names = src.namelist()
        if (
            len(names) > 4000
            or len(set(names)) != len(names)
            or sum(i.file_size for i in src.infolist()) > 144 * MiB
            or "word/document.xml" not in names
        ):
            raise DocumentError("Недопустимый состав или размер DOCX.")
        for name in names:
            if re.search(
                r"vbaproject|macros|activex|embeddings|_xmlsignatures|altchunk|^/|\.\.", name, re.I
            ):
                raise DocumentError(
                    "Есть макросы, подпись или вложения. Предоставьте безопасную копию без активных частей."
                )
            data = src.read(name)
            if name.endswith((".xml", ".rels")):
                if re.search(b"<!DOCTYPE|<!ENTITY|macroEnabled", data, re.I):
                    raise DocumentError("Активное содержимое DOCX не поддерживается.")
                tree = etree.fromstring(
                    data, etree.XMLParser(resolve_entities=False, no_network=True)
                )
                if name.endswith(".rels"):
                    for child in tree:
                        if child.get("TargetMode") == "External" or re.match(
                            r"[a-z]+:|[/\\]{2}", child.get("Target", ""), re.I
                        ):
                            if not child.get("Type", "").endswith("/hyperlink"):
                                raise DocumentError(
                                    "В документе есть внешняя связь. Встройте связанные файлы в исходник."
                                )
                            child.set("Target", "#")
                            notes.append("Внешние ссылки отключены. Текст сохранён.")
                    data = etree.tostring(tree, encoding="utf-8", xml_declaration=True)
                if name.startswith("word/") and not name.endswith(".rels"):
                    for node in tree.xpath("//*[local-name()='instrText']"):
                        if re.search(r"\bHYPERLINK\s+(?!\s*\\l\b)", node.text or "", re.I):
                            node.text = ' HYPERLINK \\l "StudioBody" '
                            notes.append("Внешние ссылки отключены. Текст сохранён.")
                            data = etree.tostring(tree, encoding="utf-8", xml_declaration=True)
                    inst = " ".join(
                        tree.xpath(
                            "//*[local-name()='instrText']/text()|//@*[local-name()='instr']"
                        )
                    )
                    if re.search(
                        r"\b(?:DDE(?:AUTO)?|INCLUDE\w*|DATABASE|LINK|MACROBUTTON|RD)\b", inst, re.I
                    ) or tree.xpath("//*[local-name()='altChunk' or local-name()='object']"):
                        raise DocumentError(
                            "Обнаружены внешние поля или активные объекты. Замените их локальным содержимым."
                        )
                    if tree.xpath(
                        "//*[local-name()='ins' or local-name()='del' or local-name()='moveFrom' or local-name()='commentRangeStart']"
                    ):
                        notes.append(
                            "Есть исправления или комментарии Word. Завершите рецензирование в оригинале."
                        )
                    if name == "word/document.xml" and tree.xpath("//*[local-name()='vanish']"):
                        notes.append("Есть скрытый текст. Сверьте исходник в Word.")
            out.writestr(name, data)
    return list(dict.fromkeys(notes))


def word_text(doc):
    """Сохраняет соседство граф и добавляет текст всех колонтитулов."""
    values = []
    for part in [doc.part] + [
        r.target_part for r in doc.part.rels.values() if r.reltype.endswith(("/header", "/footer"))
    ]:
        for p in part.element.xpath(".//w:p"):
            if p.xpath("./w:pPr/w:pStyle[starts-with(@w:val,'TOC')]"):
                continue
            val = "".join(p.xpath(".//w:t/text()"))
            if val:
                values.append(val)
    return "\n".join(values)


def stamp(text):
    """Читает исходное обозначение и видимый номер независимо от порядка загрузки."""
    attrs = dict(extract(text[:12000] + "\n" + text[-2200:]))
    match = re.search(r"(?im)^\s*лист\s*[:№]?\s*(\d{1,5})\b", text)
    return attrs.get("code", ""), match[1] if match else ""


def paired_sort_handles(data):
    """LibreDWG пропускает ключ по умолчанию в SORTENTSTABLE. Он равен handle объекта."""

    def normalize_table(match):
        """Сохраняет явно заданный порядок и дополняет только непарный код 331."""
        return re.sub(
            rb"(?m)^(331\r?\n([A-Fa-f0-9]+)(\r?\n))(?=331\r?$|\Z)",
            rb"\1  5\3\2\3",
            match[0],
        )

    return re.sub(
        rb"(?ms)^100\r?\nAcDbSortentsTable\r?\n.*?(?=^  0\r?$)",
        normalize_table,
        data,
    )


def cad(source, out):
    """Печатает непустые листы или вид модели локально без подключения ссылок."""
    import ezdxf
    from ezdxf.addons.drawing import Frontend, RenderContext, layout, pymupdf
    from ezdxf.addons.drawing.config import BackgroundPolicy, Configuration

    class Render(pymupdf.PyMuPdfRenderBackend):
        """Сбрасывает группы в том же порядке, избегая квадратичного копирования потока PDF."""

        pending = 0

        def flush_batch(self, shape):
            """Фиксирует только целые контуры вместе с параметрами заливки."""
            self.pending += 1
            if self.pending >= 512:
                shape.commit()
                self.pending = 0

        def finish_line(self, shape, properties, close):
            """Печатает линию без изменения масштаба."""
            super().finish_line(shape, properties, close)
            self.flush_batch(shape)

        def finish_filling(self, shape, properties):
            """Сохраняет составные заливки целиком."""
            super().finish_filling(shape, properties)
            self.flush_batch(shape)

    class Backend(pymupdf.PyMuPdfBackend):
        """Ограничивает буфер через штатный интерфейс ezdxf."""

        make_backend = Render

    recovered = False
    if source.suffix == ".dwg":
        if source.read_bytes()[:4] != b"AC10" or not shutil.which("dwg2dxf"):
            raise DocumentError("Не удалось открыть DWG. Приложите исходный DXF или печатный PDF.")
        path = out / "drawing.dxf"
        proc = subprocess.run(
            ["dwg2dxf", "-o", str(path), str(source)], capture_output=True, timeout=90, cwd=out
        )
        if proc.returncode or not path.is_file():
            raise DocumentError("Версия DWG не прочитана. Приложите контрольный PDF.")
        raw = path.read_bytes()
        fixed = paired_sort_handles(raw)
        if fixed != raw:
            path.write_bytes(fixed)
            recovered = True
        del raw, fixed
        source = path
    try:
        drawing = ezdxf.readfile(source)
    except (ValueError, ezdxf.DXFError) as exc:
        # LibreDWG иногда создаёт пустой дубликат ENDBLK с недопустимым нулевым handle.
        if source.name != "drawing.dxf":
            raise DocumentError("Нарушена структура DXF. Приложите контрольный PDF.") from exc
        from ezdxf import recover

        data = re.sub(rb"(?m)^(ENDBLK\r?\n) *5\r?\n0\r?\n", rb"\1", source.read_bytes())
        try:
            drawing, report = recover.read(io.BytesIO(data))
        except (ValueError, ezdxf.DXFError, IndexError, KeyError) as error:
            raise DocumentError(
                "Не удалось восстановить связи объектов DWG. Нужна контрольная печать."
            ) from error
        recovered = True
        if report.errors:
            raise DocumentError("Не удалось восстановить структуру DWG. Нужна контрольная печать.")

    if any(b.block.is_xref or b.block.is_xref_overlay for b in drawing.blocks) or drawing.query(
        "IMAGE PDFUNDERLAY DGNUNDERLAY OLE2FRAME"
    ):
        raise DocumentError("Есть внешние объекты САПР. Встройте их или приложите контрольный PDF.")
    spaces = [
        s
        for s in drawing.layouts
        if s.name != "Model" and any(t.dxftype() != "VIEWPORT" or t.dxf.id != 1 for t in s)
    ]
    result = pdf.open()
    formats = []
    for space in spaces or [drawing.modelspace()]:
        if len(space) > 200000 or len(result) >= MAX_PAGES:
            raise DocumentError("Слишком сложный чертёж.")
        target = Backend()
        config = Configuration(background_policy=BackgroundPolicy.WHITE)
        Frontend(RenderContext(drawing), target, config=config).draw_layout(space, finalize=True)
        if not target.records:
            raise DocumentError("Нет печатной геометрии. Приложите PDF.")
        paper = (
            layout.Page.from_dxf_layout(space)
            if spaces
            else layout.Page(420, 297, margins=layout.Margins.all(5))
        )
        settings = layout.Settings(fit_page=not bool(spaces), scale=1, crop_at_margins=False)
        with pdf.open(stream=target.get_pdf_bytes(paper, settings=settings), filetype="pdf") as one:
            formats.append(
                f"{paper.width:g}×{paper.height:g} → {one[0].rect.width * 25.4 / 72:.1f}×{one[0].rect.height * 25.4 / 72:.1f} мм, поворот {settings.content_rotation}°"
            )
            result.insert_pdf(one)
    path = out / "cad.pdf"
    result.save(path)
    result.close()
    note = (
        "САПР. Проверьте геометрию, шрифты и масштаб по контрольной печати."
        if spaces
        else "Вид модели вписан в А3. Проверьте масштаб и шрифты."
    )
    note += (
        " "
        + ", ".join(formats[:10])
        + (". Лист 1:1 в единицах бумаги." if spaces else ". Масштаб модели не установлен.")
    )
    fonts = {Path(s.dxf.font).name for s in drawing.styles if s.dxf.font}
    if fonts:
        note += " Проверьте подстановку шрифтов " + ", ".join(sorted(fonts)[:10])
    if recovered:
        note += " Восстановлены служебные записи DWG. Сверьте порядок отрисовки слоёв."
    return path, note


def text_page(page, doc, notes, vectors=None):
    """Восстанавливает редактируемые строки, таблицы и рисунки по координатам PDF."""
    tables = []
    paths = page.get_drawings()
    if len(paths) < 1800:
        tables = [
            t
            for t in page.find_tables(strategy="lines_strict").tables
            if t.row_count > 1 and t.col_count > 1
        ]
    content = [(t.bbox[1], t.bbox[0], "table", t) for t in tables]
    figures = regions(page, paths, tables, notes)
    for box in figures:
        scale = min(4, 3000 / max(box.width, box.height))
        pix = page.get_pixmap(
            matrix=pdf.Matrix(scale, scale), clip=box * page.rotation_matrix, annots=False
        )
        content.append(
            (
                box.y0,
                box.x0,
                "image",
                dict(image=pix.tobytes("png"), bbox=list(box), size=(pix.width, pix.height)),
            )
        )
    if figures:
        notes.append(
            f"Рисунки PDF по контурам, областей {len(figures)}. Сверьте подписи в просмотре."
        )
    for b in page.get_text("dict")["blocks"]:
        x, y, u, v = b["bbox"]
        if b["type"] == 1:
            if not any(t.contains(pdf.Rect(b["bbox"])) for t in figures):
                content.append((y, x, "image", b))
            continue
        lines = []
        for line in b["lines"]:
            if any(
                pdf.Rect(t.bbox).contains(pdf.Rect(line["bbox"]).tl + pdf.Point(1, 1))
                for t in tables
            ):
                continue
            if any(t.contains(pdf.Rect(line["bbox"])) for t in figures):
                continue
            txt = "".join(s["text"] for s in line["spans"]).strip()
            if txt:
                lines.append(txt)
        if not lines:
            continue
        if any(c in " ".join(lines) for c in "∫Σ√=^"):
            notes.append("Формулу из PDF проверьте по оригиналу.")
        if len(lines) > 1 and any(len(x) < 3 for x in lines):
            notes.append("Проверьте порядок чтения колонок PDF.")
        content.append((y, x, "text", " ".join(lines)))
    for y, x, kind, obj in sorted(content, key=lambda c: c[:2]):
        if kind == "text":
            doc.add_paragraph(obj)
        if kind == "image":
            try:
                doc.add_picture(
                    io.BytesIO(obj["image"]),
                    width=Mm(
                        min(
                            155,
                            (obj["bbox"][2] - x) * 25.4 / 72,
                            190 * (obj["bbox"][2] - x) / max(1, obj["bbox"][3] - y),
                        )
                    ),
                )
                if vectors is not None and obj.get("size"):
                    vectors.append((obj["size"], obj["bbox"]))
            except Exception:
                notes.append("Потеря рисунка при преобразовании. Приложите DOCX.")
        if kind == "table":
            if obj.col_count > 60 or obj.row_count > 2000:
                raise DocumentError("Слишком большая сетка таблицы.")
            table = doc.add_table(rows=obj.row_count, cols=obj.col_count)
            for row, values in zip(table.rows, obj.extract()):
                for cell, value in zip(row.cells, values):
                    cell.text = value or ""


def restore_documents(doc, source, root, idx, entry, notes, text):
    """Делит свой том только при однозначных границах самостоятельных ТЧ."""
    saved = doc.settings.element.xpath(".//w:docVar[@w:name='StudioMap']/@w:val")
    if not saved or len(saved[0]) > 200000:
        return []
    try:
        parts = json.loads(saved[0])
    except ValueError:
        return []
    if not isinstance(parts, list) or not 1 < len(parts) <= 24:
        return []
    if len(parts) * source.stat().st_size > 64 * MiB or any(
        not isinstance(u, dict) or u.get("page") or u.get("role") not in ("text", "offer", "spec")
        for u in parts
    ):
        return []
    body = doc.element.body
    positions = [
        i
        for i, c in enumerate(body)
        if c.xpath(".//w:bookmarkStart[starts-with(@w:name,'NTUnit')]")
    ]
    first = next(
        (i for i, c in enumerate(body) if c.xpath(".//w:bookmarkStart[@w:name='StudioBody']")), None
    )
    if first is None or len([i for i in positions if i >= first]) != len(parts):
        return []
    starts = positions[-len(parts) :]
    if any(not body[i - 1].xpath("./w:pPr/w:sectPr") for i in starts[1:]):
        return []
    result = []
    for n, (part, start, stop) in enumerate(zip(parts, starts, starts[1:] + [len(body)])):
        piece = Document(source)
        target = piece.element.body
        nodes = list(target)
        if stop < len(nodes):
            sep = nodes[stop - 1]
            if sep.xpath(".//w:t|.//w:drawing"):
                return []
            target.replace(nodes[-1], sep.xpath("./w:pPr/w:sectPr")[0])
            for node in nodes[stop - 1 : -1]:
                target.remove(node)
        for node in nodes[:start]:
            target.remove(node)
        piece.save(root / f"unit-{n}.docx")

        def value(key):
            """Возвращает только значение проверяемой графы."""
            v = part.get(key)
            return v[:120] if isinstance(v, str) else ""

        result.append(
            (
                dict(
                    id=f"{idx}_r{n}",
                    restored=n,
                    role=part["role"],
                    name=entry["name"] + f" · часть {n + 1}",
                    format=".docx",
                    page=None,
                    sheet=value("sheet"),
                    code=value("code"),
                    caption=value("caption"),
                    notes=notes
                    + ["Границы документа восстановлены из закладок. Сверьте состав тома."],
                ),
                text,
            )
        )
    return result


def analyze(folder, manifest, progress):
    """Подготавливает повторно используемые входы. Изменения не затрагивают оригинал."""
    inputs = []
    for idx, entry in enumerate(manifest):
        progress(f"Разбор файла {idx + 1} из {len(manifest)}")
        root = folder / str(idx)
        source = root / ("original" + Path(entry["name"]).suffix.lower())
        ext = source.suffix
        notes = []
        if ext in (".docx", ".doc"):
            if ext == ".doc":
                if not olefile.isOleFile(source):
                    raise DocumentError("Формат DOC не подтверждён.")
                with olefile.OleFileIO(source) as ole:
                    if any(
                        re.search("vba|macros|objectpool|encrypt", str(item), re.I)
                        for item in ole.listdir()
                    ):
                        raise DocumentError("Защита, макросы или вложения DOC. Нужна чистая копия.")
                source = office(source, root, "docx")
                notes.append("DOC преобразован локально. Проверьте разрывы и формулы.")
            target = root / "input.docx"
            notes.extend(check_word(source, target))
            doc = Document(target)
            text = word_text(doc)
            if len(text) > 1200000:
                raise DocumentError("Слишком много текста.")
            own = bool(doc.element.body.xpath(".//w:bookmarkStart[@w:name='StudioBody']"))
            role = classify(text, not text.strip() and bool(doc.inline_shapes))
            if own or (
                role == "title"
                and (
                    len(doc.paragraphs) > 25
                    or doc.tables
                    or any(p.style.name.startswith("Heading") for p in doc.paragraphs)
                )
            ):
                role = "text"
            if own:
                from domain.documentation import LABELS

                saved = doc.settings.element.xpath(".//w:docVar[@w:name='StudioRecords']/@w:val")
                if saved:
                    attributes = json.loads(saved[0])
                    if isinstance(attributes, dict):
                        known = [
                            f"{label}: {attributes[k]}"
                            for k, label in LABELS.items()
                            if isinstance(attributes.get(k), str)
                            and attributes[k]
                            and attributes[k] in text
                        ]
                        text = "\n".join(known)
                notes.append("Результат Студии. Обновлены служебные страницы.")
                restored = restore_documents(doc, target, root, idx, entry, notes, text)
                if restored:
                    inputs.extend(restored)
                    continue
                if len(doc.sections) > 3:
                    notes.append(
                        "Проверьте границы разделов. Для повторной сборки смешанного тома загрузите исходный комплект."
                    )

            if role == "drawing":
                source = office(target, root)
                notes.append("Графические страницы Word сохранены в печатном представлении.")
            else:
                code, sheet = stamp(text)
                inputs.append(
                    (
                        dict(
                            id=str(idx),
                            name=entry["name"],
                            format=ext,
                            role=role,
                            page=None,
                            sheet=sheet,
                            code=code,
                            notes=notes,
                        ),
                        text,
                    )
                )
                continue
        if ext in (".dxf", ".dwg"):
            source, note = cad(source, root)
            notes.append(note)
        if b"%PDF-" not in source.read_bytes()[:1024]:
            raise DocumentError("Заголовок PDF не найден.")
        with pdf.open(source, filetype="pdf") as pdfdoc:
            if pdfdoc.needs_pass or pdfdoc.embfile_count() or pdfdoc.get_sigflags() > 0:
                raise DocumentError(
                    "PDF защищён, подписан или содержит вложения. Пришлите рабочую копию."
                )
            if len(pdfdoc) + len(inputs) > MAX_PAGES:
                raise DocumentError("Превышено ограничение страниц.")
            for page in pdfdoc:
                if max(page.rect.width, page.rect.height) > 5000:
                    raise DocumentError("Слишком большой лист PDF.")
                text = page.get_text(sort=True)
                paths = page.get_cdrawings()
                mark = read_stamp(page, paths)
                printed = (
                    mark["found"]
                    or len(paths) > 120
                    and bool(re.search(r"Изм\.?\s+(?:внес|Лист)|(?:взам|инв)\.?\s*№", text, re.I))
                )
                drawing = (
                    printed
                    or ext != ".pdf"
                    or len(paths) > 450
                    or (
                        page.rect.width > page.rect.height
                        and re.search(r"Масштаб|Стадия|Черт[её]ж", text, re.I)
                    )
                )
                role = "drawing" if ext != ".pdf" or printed else classify(text, drawing)
                code, sheet = stamp(text)
                issues = notes.copy()
                if printed:
                    code = mark["code"] or code
                    sheet = str(mark["number"] or sheet)
                    issues.append(
                        "Исходный бланк сохранён целиком. Реквизиты внизу справа уточните в САПР. Для обработки таблицы выберите спецификацию."
                    )
                issues.append(
                    f"Источник {page.rect.width * 25.4 / 72:.1f}×{page.rect.height * 25.4 / 72:.1f} мм, поворот {page.rotation}°."
                )
                if not text.strip() and not drawing:
                    issues.append("Нет читаемого текста. Нужен DOCX или укажите графический лист.")
                if "\ufffd" in text:
                    issues.append("Повреждена карта символов. Сверьте исходник.")
                if len(text) > 120000:
                    raise DocumentError("Слишком плотная страница.")
                inputs.append(
                    (
                        dict(
                            id=f"{idx}_{page.number + 1}",
                            name=entry["name"],
                            role=role,
                            format=ext,
                            page=page.number + 1,
                            code=code,
                            sheet=sheet,
                            notes=issues,
                            stamp=printed,
                            stampInfo=mark,
                        ),
                        text,
                    )
                )
    if not inputs or len(inputs) > MAX_PAGES:
        raise DocumentError("Нет читаемых страниц или их число превышает допустимое.")
    for unit, text in inputs:
        unit.setdefault("stamp", False)
        unit["checks"] = [
            label
            for token, label in [
                (r"(?im)^\s*Примечание\s*$", "Уберите заголовок «Примечание» в САПР"),
                (r"\b[МM]\s*\d+:\d+", "Проверьте букву М в масштабе"),
                (r"Позиц\w+ отделки", "Уточните «Поз. отделки»"),
            ]
            if re.search(token, text)
        ]
    info = metadata(inputs, LocalDirectory(PROFILE["projects"]), PROFILE)
    info["units"] = [unit for unit, _ in inputs]
    write(folder / "meta.json", info)
