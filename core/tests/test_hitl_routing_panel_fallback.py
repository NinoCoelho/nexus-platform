# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""suppress_web_prompt: o painel do Chrome só "é dono" do prompt se estiver conectado."""
from platform_core.server import hitl_routing


class _Store:
    def __init__(self, n: int) -> None:
        self._n = n

    def panel_subscribers(self, session_id: str) -> int:
        return self._n


def _panel(monkeypatch, is_panel: bool) -> None:
    monkeypatch.setattr(hitl_routing, "session_is_chrome_panel", lambda sid: is_panel)


def test_panel_session_without_panel_connected_is_not_suppressed(monkeypatch):
    _panel(monkeypatch, True)
    assert hitl_routing.suppress_web_prompt("s1", _Store(0)) is False


def test_panel_session_with_panel_connected_is_suppressed(monkeypatch):
    _panel(monkeypatch, True)
    assert hitl_routing.suppress_web_prompt("s1", _Store(1)) is True


def test_panel_session_without_store_keeps_legacy_suppression(monkeypatch):
    _panel(monkeypatch, True)
    assert hitl_routing.suppress_web_prompt("s1") is True


def test_non_panel_session_never_suppressed(monkeypatch):
    _panel(monkeypatch, False)
    assert hitl_routing.suppress_web_prompt("s1", _Store(5)) is False
