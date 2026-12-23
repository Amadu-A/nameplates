"""Ограниченное извлечение текста Word без автоматизации Office, ссылок и макросов."""

import re
import zipfile

import olefile
from defusedxml.ElementTree import fromstring

MAX_TEXT = 2_000_000


def binary(path):
    """Читает основную историю Word 97–2003 по таблице фрагментов FIB/CLX."""
    with olefile.OleFileIO(str(path)) as doc:
        if doc.exists("EncryptedPackage") or doc.exists("EncryptionInfo"):
            raise PermissionError
        word = doc.openstream("WordDocument").read()
        flags = int.from_bytes(word[10:12], "little")
        if flags & 0x8100:
            raise PermissionError
        table = doc.openstream("1Table" if flags & 512 else "0Table").read()
    start = int.from_bytes(word[418:422], "little")
    clx = table[start : start + int.from_bytes(word[422:426], "little")]
    offset = 0
    while clx[offset] == 1:
        offset += 3 + int.from_bytes(clx[offset + 1 : offset + 3], "little")
    size = int.from_bytes(clx[offset + 1 : offset + 5], "little")
    if clx[offset] != 2 or not 16 <= size <= 600004 or (size - 4) % 12:
        raise ValueError
    pieces = clx[offset + 5 : offset + 5 + size]
    count = (size - 4) // 12
    body = int.from_bytes(word[76:80], "little")
    if not 0 < body <= MAX_TEXT or len(pieces) != size:
        raise ValueError
    chunks = []
    previous = 0
    for i in range(count):
        a, b = [int.from_bytes(pieces[k : k + 4], "little") for k in (4 * i, 4 * i + 4)]
        if a >= body:
            break
        if b <= a or (i and a != previous) or (not i and a != 0):
            raise ValueError
        previous = b
        idx = 4 * (count + 1) + 8 * i + 2
        pos = int.from_bytes(pieces[idx : idx + 4], "little")
        compact = bool(pos & 0x40000000)
        if compact:
            pos = (pos & 0x3FFFFFFF) // 2
        n = (min(body, b) - a) * (1 if compact else 2)
        if pos + n > len(word):
            raise ValueError
        chunks.append(
            word[pos : pos + n].decode("cp1251" if compact else "utf-16le", errors="replace")
        )
    return re.split(r"[\r\x07]", "".join(chunks))


def paragraphs(path):
    """Для OOXML разбирает только локальный XML тела с сохранением номеров абзацев."""
    if olefile.isOleFile(str(path)):
        return "DOC", binary(path)
    with zipfile.ZipFile(path) as archive:
        info = archive.getinfo("word/document.xml")
        if info.file_size > 12_000_000 or len(archive.infolist()) > 2048:
            raise ValueError
        data = fromstring(archive.read(info), forbid_dtd=True)
    return "DOCX", [
        "".join(t.text or "" for t in p.iterfind(".//{*}t")) for p in data.iterfind(".//{*}p")
    ]


def table_rows(path):
    """Извлекает реальные границы строк и ячеек после проверки размеров архива."""
    with zipfile.ZipFile(path) as archive:
        data = fromstring(archive.read("word/document.xml"), forbid_dtd=True)
    for table in data.iterfind(".//{*}tbl"):
        yield [
            ["".join(t.text or "" for t in c.iterfind(".//{*}t")) for c in r.iterfind("./{*}tc")]
            for r in table.iterfind("./{*}tr")
        ]


def read_word(path):
    """Сохраняет абзацы с контекстом, не назначая значения всем изделиям."""
    kind, parts = paragraphs(path)
    if sum(map(len, parts)) > MAX_TEXT:
        raise ValueError
    return dict(
        format=kind,
        body=[
            (i, " ".join(re.sub(r"[\x00-\x1f]", " ", s).split()))
            for i, s in enumerate(parts, 1)
            if s.strip()
        ],
    )
