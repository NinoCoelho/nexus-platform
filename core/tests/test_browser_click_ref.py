"""BrowserInstance._act_click: ref is 1-based and must never wrap around."""

from __future__ import annotations

import pytest

from platform_core.browser.manager import BrowserError, BrowserInstance


def _inst(elements):
    inst = object.__new__(BrowserInstance)
    inst._find_cache = {"key": ("h", None), "elements": elements}
    sent: list = []

    async def _sig(_args):
        return {"textHash": "h"}

    async def _send(method, params=None, *a, **k):
        sent.append(method)
        return {}

    inst._page_signature = _sig
    inst._send = _send
    inst.sent = sent
    return inst


@pytest.mark.parametrize("ref", [0, -1, -2, 3])
async def test_out_of_range_ref_is_rejected(ref):
    inst = _inst([{"selector": "#a"}, {"selector": "#b"}])
    with pytest.raises(BrowserError, match="no element with ref"):
        await inst._act_click({"ref": ref})
    assert inst.sent == []
