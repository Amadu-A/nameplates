# Dockerfile
# Изолированный HTTP-сервис без модели, базы данных и прав администратора.
FROM python:3.12-slim-bookworm AS dwg
RUN apt-get update && apt-get install -y --no-install-recommends build-essential curl xz-utils ca-certificates libpcre2-dev libreadline-dev libxml2-dev pkg-config zlib1g-dev
WORKDIR /build
# В 0.13.4 экспорт DXF инвертирует цвет даже у включённых слоёв.
# Ограничиваем смену знака флагом off, не включая невидимые элементы чертежа.
RUN curl -fsSL --retry 4 https://github.com/LibreDWG/libredwg/releases/download/0.13.4/libredwg-0.13.4.tar.xz -o src.tar.xz \
    && echo '7e153ea4dac4cbf3dc9c50b9ef7a5604e09cdd4c5520bcf8017877bbe1422cd5  src.tar.xz' | sha256sum -c - \
    && tar -xJf src.tar.xz --strip-components=1 \
    && grep -Fq 'FIELD_VALUE (color.index) = - FIELD_VALUE(color.index);' src/dwg.spec \
    && sed -i 's/FIELD_VALUE (color.index) = - FIELD_VALUE(color.index);/if (FIELD_VALUE (off) \&\& FIELD_VALUE (color.index) > 0) FIELD_VALUE (color.index) = - FIELD_VALUE(color.index);/' src/dwg.spec \
    && ./configure --disable-shared --disable-bindings --disable-werror CFLAGS="-O1" \
    && make -C src -j2 && make -C programs -j2 dwg2dxf dxf2dwg

FROM python:3.12-slim-bookworm AS dependencies
RUN apt-get update && apt-get install -y --no-install-recommends libreoffice-writer fontconfig fonts-wine fonts-liberation2 fonts-dejavu-core libseccomp2 libpcre2-8-0 libreadline8 libxml2 libgomp1 \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY requirements.txt .
RUN pip install --timeout 150 --retries 6 --no-cache-dir -r requirements.txt && useradd --uid 10001 --create-home appuser
COPY --from=dwg /build/programs/dwg2dxf /build/programs/dxf2dwg /usr/local/bin/
COPY assets/studio/*.ttf /usr/local/share/fonts/
RUN cp /usr/share/wine/fonts/tahoma*.ttf /usr/local/share/fonts/ && fc-cache -f && fc-match Tahoma | grep -i tahoma && dwg2dxf --version && soffice --version

FROM dependencies
COPY . .
# Кэш шрифтов ezdxf готовится в образе; для импорта используется только временный том.
RUN python -c "from pathlib import Path; from ezdxf.fonts import fonts; fonts.font_manager.build(['/app/static/fonts'], support_dirs=False); cache=Path('/home/appuser/.cache/ezdxf'); cache.mkdir(parents=True, exist_ok=True); (cache/'font_manager_cache.json').write_text(fonts.font_manager.dumps())"
USER 10001
EXPOSE 8001
CMD ["python", "-m", "uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8001", "--no-access-log"]
