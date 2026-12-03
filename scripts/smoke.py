"""Проверка запущенного сервиса: health, шрифты, расчёт и все доступные форматы."""

import argparse
import json
import urllib.request
from pathlib import Path


def main():
    """Проверяет демонстрационные данные без сохранения файлов и пользовательских реквизитов."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:8001")
    args = parser.parse_args()
    base = args.url.rstrip("/")
    root = Path(__file__).resolve().parents[1]
    catalog = json.loads((root / "catalog.json").read_text(encoding="utf-8"))
    payload = json.dumps({"values": [row[1] for row in catalog]}).encode()
    for path in (
        "/health",
        "/",
        "/static/fonts/europecond.otf",
        "/static/fonts/segoe-ui-semibold.ttf",
    ):
        with urllib.request.urlopen(base + path, timeout=10) as response:
            content = response.read()
            assert content and response.status == 200
            if path == "/health":
                assert json.loads(content) == {"status": "ok"}
            if path.endswith(".otf"):
                assert content[:4] == b"OTTO"
            if path.endswith(".ttf"):
                assert content[:4] == b"\x00\x01\x00\x00"
        print(f"OK GET {path}")
    for path in ("/api/layout", "/api/render", "/api/export/pdf", "/api/export/dxf"):
        request = urllib.request.Request(
            base + path, data=payload, headers={"Content-Type": "application/json"}
        )
        with urllib.request.urlopen(request, timeout=30) as response:
            content = response.read()
        if path == "/api/layout":
            data = json.loads(content)
            assert data["report"]["valid"] and data["report"]["geometry"]["W"] == 200
        elif path == "/api/render":
            assert b'width="200mm"' in content and b"base64," in content
        elif path.endswith("pdf"):
            assert content.startswith(b"%PDF-")
        else:
            assert b"AC1024" in content and b"TEXT" in content and b"HATCH" in content
        print(f"OK POST {path} ({len(content)} bytes)")


if __name__ == "__main__":
    main()
