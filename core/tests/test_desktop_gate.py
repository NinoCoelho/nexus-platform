# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Controle do desktop só com modelo vision: gate do turno + roteamento automático."""

import json

import pytest

from platform_core import desktop_gate
from platform_core.agent import context as ctx
from platform_core.routing.auto import classify_turn


@pytest.fixture(autouse=True)
def _no_config(monkeypatch):
    monkeypatch.setattr(desktop_gate, "_config", lambda: None)


def _on(model):
    token = ctx.CHOSEN_MODEL.set(model)
    return token


def test_gate_follows_the_turn_model():
    t = _on("glm-5.3-flash")
    try:
        assert desktop_gate.turn_has_vision() is True
    finally:
        ctx.CHOSEN_MODEL.reset(t)
    t = _on("glm-5.2")
    try:
        assert desktop_gate.turn_has_vision() is False
    finally:
        ctx.CHOSEN_MODEL.reset(t)


def test_unknown_model_fails_closed(monkeypatch):
    monkeypatch.delenv("NEXUS_LLM_MODEL", raising=False)
    t = _on("modelo-que-nao-existe")
    try:
        assert desktop_gate.turn_has_vision() is False
    finally:
        ctx.CHOSEN_MODEL.reset(t)


def test_refusal_is_actionable_and_machine_readable(monkeypatch):
    monkeypatch.setattr(desktop_gate, "vision_model_ids", lambda: ["glm-5.3-flash"])
    err = json.loads(desktop_gate.refusal("desktop_act"))["error"]
    assert err["code"] == "vision_model_required"
    assert "glm-5.3-flash" in err["message"] and "switch" in err["message"]


def test_session_memory_is_bounded():
    for i in range(desktop_gate._MAX_SESSIONS + 50):
        desktop_gate.mark_session(f"s{i}")
    assert not desktop_gate.session_uses_desktop("s0")
    assert desktop_gate.session_uses_desktop(f"s{desktop_gate._MAX_SESSIONS + 49}")
    desktop_gate.mark_session("")  # vazio é ignorado
    assert not desktop_gate.session_uses_desktop("")


@pytest.mark.parametrize("msg", [
    "abre a calculadora na minha tela e soma 2+2",
    "take a screenshot and click on Save",
    "usa o meu computador para abrir o ERP",
    "haz clic en el botón de mi pantalla",
])
def test_desktop_requests_route_as_vision_only_when_enabled(msg):
    assert classify_turn(message=msg, desktop_enabled=True) == "vision"
    assert classify_turn(message=msg, desktop_enabled=False) != "vision"


def test_follow_up_in_a_desktop_session_stays_on_vision():
    assert classify_turn(message="ok", desktop_enabled=True, desktop_session=True) == "vision"
    assert classify_turn(message="ok", desktop_enabled=False, desktop_session=True) != "vision"


def test_code_talk_about_screens_is_not_a_desktop_request():
    assert classify_turn(message="fix the login screen component, it renders twice", desktop_enabled=True) != "vision"


# ── plataforma: o gateway (flag `vision` da tabela de modelos) é a autoridade ──
@pytest.mark.parametrize(("chosen", "expected"), [
    ("GLM-Flash", True), ("glm-flash", True), ("GLM+", True), ("GLM", False),
    (None, True), ("auto", True), ("_env/default", True), ("auto:cheapest", True),
])
def test_gateway_flag_decides_in_platform_mode(monkeypatch, chosen, expected):
    monkeypatch.setenv("NEXUS_LLM_VISION_MODELS", json.dumps(["GLM-Flash", "GLM+"]))
    t = ctx.CHOSEN_MODEL.set(chosen)
    try:
        assert desktop_gate.turn_has_vision() is expected
        assert desktop_gate.vision_model_ids() == ["GLM-Flash", "GLM+"]
    finally:
        ctx.CHOSEN_MODEL.reset(t)


def test_gateway_without_any_vision_model_refuses_even_for_auto(monkeypatch):
    monkeypatch.setenv("NEXUS_LLM_VISION_MODELS", "[]")
    t = ctx.CHOSEN_MODEL.set("auto")
    try:
        assert desktop_gate.turn_has_vision() is False
        assert "No vision model is configured" in json.loads(desktop_gate.refusal("desktop_act"))["error"]["message"]
    finally:
        ctx.CHOSEN_MODEL.reset(t)
