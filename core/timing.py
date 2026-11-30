# core/timing.py
"""Единое измерение операций без содержимого пользовательских полей."""

import inspect
import logging
from functools import wraps
from time import perf_counter

logger = logging.getLogger("nameplates")


def timed(operation):
    """Измеряет sync/async операции, включая ошибки и отмену, без traceback."""

    def decorate(function):
        """Сохраняет метаданные оборачиваемой операции."""

        def emit(start, status):
            """Пишет одну итоговую запись без чувствительных данных."""
            logger.info(
                "operation_timing operation=%s duration_ms=%.3f status=%s",
                operation,
                (perf_counter() - start) * 1000,
                status,
                extra={
                    "operation": operation,
                    "status": status,
                    "duration_ms": (perf_counter() - start) * 1000,
                },
            )

        @wraps(function)
        async def asynchronous(*args, **kwargs):
            """Учитывает отмену как ошибку и сохраняет исходное исключение."""
            start, status = perf_counter(), "error"
            try:
                result = await function(*args, **kwargs)
                status = "success"
                return result
            finally:
                emit(start, status)

        @wraps(function)
        def synchronous(*args, **kwargs):
            """Измеряет синхронную операцию, не перехватывая ошибки."""
            start, status = perf_counter(), "error"
            try:
                result = function(*args, **kwargs)
                status = "success"
                return result
            finally:
                emit(start, status)

        return asynchronous if inspect.iscoroutinefunction(function) else synchronous

    return decorate
