import asyncio
import gc
import logging

import pytest

from platform_core import aio_util
from platform_core.aio_util import spawn_background


@pytest.mark.asyncio
async def test_keeps_strong_reference_until_done():
    ev = asyncio.Event()

    async def work():
        await ev.wait()

    t = spawn_background(work())
    gc.collect()
    assert t in aio_util._background_tasks
    ev.set()
    await t
    await asyncio.sleep(0)
    assert t not in aio_util._background_tasks


@pytest.mark.asyncio
async def test_exception_is_logged(caplog):
    async def boom():
        raise RuntimeError("kaput")

    with caplog.at_level(logging.ERROR):
        t = spawn_background(boom(), name="boomer")
        await asyncio.wait([t])
        await asyncio.sleep(0)
    assert any("boomer" in r.getMessage() and r.exc_info for r in caplog.records)


@pytest.mark.asyncio
async def test_cancellation_is_silent(caplog):
    async def forever():
        await asyncio.sleep(60)

    with caplog.at_level(logging.DEBUG):
        t = spawn_background(forever())
        await asyncio.sleep(0)
        t.cancel()
        await asyncio.wait([t])
        await asyncio.sleep(0)
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert t not in aio_util._background_tasks
