"""``busy_with_turn`` must read the worker's real ``/turn/active`` answer."""

import httpx
import pytest

from nexus_platform_server.worker_handle import busy_with_turn


class _Handle:
    def __init__(self, running: bool) -> None:
        def answer(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/sessions":
                return httpx.Response(200, json=[{"id": "s1"}])
            return httpx.Response(200, json={"running": running})

        self.client = httpx.AsyncClient(transport=httpx.MockTransport(answer), base_url="http://w")


@pytest.mark.parametrize("running", [True, False])
async def test_busy_follows_running(running: bool) -> None:
    assert await busy_with_turn(_Handle(running)) is running  # type: ignore[arg-type]
