# tests/test_timing.py
"""Проверяет единый timing-декоратор: метаданные, ошибки и отмену async."""

import asyncio
import logging

import pytest

from core.timing import timed


@pytest.mark.parametrize("asynchronous", [False, True])
@pytest.mark.parametrize("failure", [False, True])
def test_timing(caplog, asynchronous, failure):
    """Одна операция пишет одну запись с временем и корректным статусом."""

    def sync_operation():
        """Имитирует обычную операцию или ожидаемую ошибку."""
        if failure:
            raise ValueError("test")
        return 7

    async def async_operation():
        """Имитирует асинхронную операцию с тем же контрактом."""
        return sync_operation()

    original = async_operation if asynchronous else sync_operation
    decorated = timed("test")(original)
    assert decorated.__name__ == original.__name__
    with caplog.at_level(logging.INFO, logger="nameplates"):
        if failure:
            with pytest.raises(ValueError):
                asyncio.run(decorated()) if asynchronous else decorated()
        else:
            assert (asyncio.run(decorated()) if asynchronous else decorated()) == 7
    record = caplog.records[-1]
    assert len(caplog.records) == 1
    assert record.duration_ms >= 0
    assert record.status == ("error" if failure else "success")


def test_cancel(caplog):
    """Отмена не подавляется и не регистрируется как успех."""

    @timed("cancel")
    async def cancelled():
        """Имитирует отмену вызывающей задачи."""
        raise asyncio.CancelledError()

    with caplog.at_level(logging.INFO, logger="nameplates"), pytest.raises(asyncio.CancelledError):
        asyncio.run(cancelled())
    assert caplog.records[-1].status == "error"
