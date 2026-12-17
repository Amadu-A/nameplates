# Dockerfile
# Изолированный HTTP-сервис без модели, базы данных и прав администратора.
FROM python:3.12-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && useradd --uid 10001 --create-home appuser
COPY . .
# Кэш шрифтов ezdxf готовится в образе; для импорта используется только временный том.
RUN python -c "from pathlib import Path; from ezdxf.fonts import fonts; fonts.font_manager.build(['/app/static/fonts'], support_dirs=False); cache=Path('/home/appuser/.cache/ezdxf'); cache.mkdir(parents=True, exist_ok=True); (cache/'font_manager_cache.json').write_text(fonts.font_manager.dumps())"
USER 10001
EXPOSE 8001
CMD ["python", "-m", "uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8001", "--no-access-log"]
