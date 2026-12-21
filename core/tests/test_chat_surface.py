from platform_core.server.routes.chat_stream_request import resolve_surface
from platform_core.server.schemas import ChatRequest


def _req(**kw) -> ChatRequest:
    return ChatRequest(message="hi", **kw)


def test_satellite_surface_is_kept_and_stamps_new_sessions_only():
    assert resolve_surface(_req(surface="satellite")) == ("satellite", "Satellite point & chat")
    assert resolve_surface(_req(surface="satellite", session_id="s1")) == ("satellite", None)


def test_unknown_surface_falls_back_to_web():
    assert resolve_surface(_req(surface="nope")) == ("web", None)
