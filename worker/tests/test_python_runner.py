import asyncio

import httpx
import pytest

from nexus_platform_worker.python_runner import make_python_runner
from platform_core.workflows.executor import StageError


def _runner(status, body):
    return make_python_runner("http://gw", "tok", transport=httpx.MockTransport(
        lambda request: httpx.Response(status, json=body)))


def test_ok_and_error():
    assert asyncio.run(_runner(200, {"ok": True, "result": 3, "stdout": "a"})({})) == {"result": 3, "stdout": "a"}
    with pytest.raises(StageError) as err:
        asyncio.run(_runner(403, {"error": {"code": "python_not_enabled", "message": "no"}})({}))
    assert err.value.retryable is False
