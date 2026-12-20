"""Chat-export detection (by JSON structure) and parsing."""

from __future__ import annotations

import json

import pytest

from platform_core import vault_import_parsers as p


def _w(path, obj, raw=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(raw if raw is not None else json.dumps(obj), encoding="utf-8")
    return path


def _chatgpt_thread(**over):
    t = {
        "id": "c1",
        "title": "Hello",
        "create_time": 1700000000,
        "default_model_slug": "gpt-4",
        "current_node": "n3",
        "mapping": {
            "n0": {"parent": None, "message": None},
            "n1": {"parent": "n0", "message": {"author": {"role": "system"}, "content": {"parts": ["sys"]}}},
            "n2": {"parent": "n1", "message": {"author": {"role": "user"}, "content": {"parts": ["hi"]},
                                                  "create_time": 1700000001}},
            "n3": {"parent": "n2", "message": {"author": {"role": "assistant"},
                                                  "content": {"parts": ["yo", {"content_type": "code", "text": "x=1", "language": "py"}]},
                                                  "metadata": {"model_slug": "gpt-4o"}}},
        },
    }
    t.update(over)
    return t


# ---- detection -------------------------------------------------------------

def test_detect_chatgpt_by_structure_not_filename_content(tmp_path):
    _w(tmp_path / "conversations.json", [_chatgpt_thread()])
    assert p.detect_format(tmp_path) == "chatgpt"


def test_detect_claude_conversations_json(tmp_path):
    _w(tmp_path / "conversations.json", [{"uuid": "u", "chat_messages": []}])
    assert p.detect_format(tmp_path) == "claude"


def test_detect_conversations_json_unknown_shape_or_empty(tmp_path):
    _w(tmp_path / "conversations.json", [{"foo": 1}])
    assert p.detect_format(tmp_path) is None
    _w(tmp_path / "conversations.json", [])
    assert p.detect_format(tmp_path) is None
    _w(tmp_path / "conversations.json", {"mapping": {}})  # dict, not list
    assert p.detect_format(tmp_path) is None


@pytest.mark.parametrize("raw", ["{not json", "", "\x00\x01"])
def test_detect_malformed_json_returns_none(tmp_path, raw):
    _w(tmp_path / "conversations.json", None, raw=raw)
    assert p.detect_format(tmp_path) is None


def test_detect_non_utf8_returns_none(tmp_path):
    (tmp_path / "conversations.json").write_bytes(b"\xff\xfe\xfa")
    assert p.detect_format(tmp_path) is None


def test_detect_gemini_paths(tmp_path):
    _w(tmp_path / "Gemini.json", [])
    assert p.detect_format(tmp_path) == "gemini"
    other = tmp_path / "t"
    _w(other / "Takeout" / "Gemini" / "Gemini.json", [])
    assert p.detect_format(other) == "gemini"


def test_detect_claude_in_arbitrary_json_scan(tmp_path):
    _w(tmp_path / "a" / "bad.json", None, raw="oops")
    _w(tmp_path / "a" / "dump.json", {"chat_messages": []})
    assert p.detect_format(tmp_path) == "claude"


def test_detect_nothing(tmp_path):
    _w(tmp_path / "x.json", {"hello": 1})
    assert p.detect_format(tmp_path) is None


def test_detect_from_filenames():
    assert p.detect_format_from_filenames(["a/b/conversations.json"]) == "chatgpt"
    assert p.detect_format_from_filenames(["Takeout/Gemini.json"]) == "gemini"
    assert p.detect_format_from_filenames(["x.json"]) == "claude_maybe"
    assert p.detect_format_from_filenames(["x.txt"]) is None


# ---- parse_chatgpt ----------------------------------------------------------

def test_chatgpt_follows_current_node_chain_and_skips_system(tmp_path):
    f = _w(tmp_path / "c.json", [_chatgpt_thread()])
    (conv,) = p.parse_chatgpt(f)
    assert [m.role for m in conv.messages] == ["user", "assistant"]
    assert conv.messages[0].content == "hi"
    assert "```py\nx=1\n```" in conv.messages[1].content
    assert conv.model == "gpt-4o"
    assert conv.source == "chatgpt" and conv.created_at.startswith("2023-11-14")


def test_chatgpt_cycle_in_mapping_terminates(tmp_path):
    t = _chatgpt_thread(current_node="a", mapping={
        "a": {"parent": "b", "message": {"author": {"role": "user"}, "content": {"parts": ["x"]}}},
        "b": {"parent": "a", "message": {"author": {"role": "assistant"}, "content": {"parts": ["y"]}}},
    })
    (conv,) = p.parse_chatgpt(_w(tmp_path / "c.json", [t]))
    assert len(conv.messages) == 2


def test_chatgpt_skips_non_dict_threads_and_empty_conversations(tmp_path):
    f = _w(tmp_path / "c.json", ["junk", 5, _chatgpt_thread(current_node="zzz")])
    assert p.parse_chatgpt(f) == []


def test_chatgpt_single_dict_accepted(tmp_path):
    assert len(p.parse_chatgpt(_w(tmp_path / "c.json", _chatgpt_thread()))) == 1


def test_chatgpt_invalid_json_raises(tmp_path):
    with pytest.raises(json.JSONDecodeError):
        p.parse_chatgpt(_w(tmp_path / "c.json", None, raw="{"))


@pytest.mark.xfail(strict=True, reason="parse_chatgpt: `\"mapping\": null` -> mapping.get on None "
                   "raises AttributeError instead of skipping the thread (vault_import_parsers.py:~150)")
def test_chatgpt_null_mapping_is_tolerated(tmp_path):
    f = _w(tmp_path / "c.json", [_chatgpt_thread(mapping=None), _chatgpt_thread(id="ok")])
    assert [c.id for c in p.parse_chatgpt(f)] == ["ok"]


# ---- parse_claude -----------------------------------------------------------

def test_claude_parses_text_tool_and_skips_blank(tmp_path):
    conv = {"uuid": "u1", "name": "", "created_at": "2024-01-01", "chat_messages": [
        {"sender": "human", "text": "  ", "content": []},
        {"sender": "human", "text": "ask me", "created_at": "t1"},
        {"sender": "assistant", "content": [
            {"type": "text", "text": "ok"},
            {"type": "tool_use", "name": "calc", "input": {"a": 1}},
            {"type": "tool_result", "content": [{"text": "42"}]},
        ]},
    ]}
    (c,) = p.parse_claude(_w(tmp_path / "c.json", [conv]))
    assert [m.role for m in c.messages] == ["user", "assistant"]
    assert c.title == "ask me"  # derived from first message when untitled
    assert "[Tool: calc]" in c.messages[1].content and "42" in c.messages[1].content
    assert c.source == "claude"


def test_claude_skips_conversations_without_messages_and_junk(tmp_path):
    f = _w(tmp_path / "c.json", [{"uuid": "a", "chat_messages": []}, "x",
                                 {"uuid": "b", "chat_messages": [{"sender": "human", "text": ""}]}])
    assert p.parse_claude(f) == []


# ---- parse_gemini -----------------------------------------------------------

def test_gemini_maps_model_role_and_single_dict(tmp_path):
    f = _w(tmp_path / "g.json", {"id": "g", "title": "T", "messages": [
        {"role": "user", "content": "q"}, {"role": "model", "text": "a"}, "junk"]})
    (c,) = p.parse_gemini(f)
    assert [(m.role, m.content) for m in c.messages] == [("user", "q"), ("assistant", "a")]


def test_gemini_empty_is_empty(tmp_path):
    assert p.parse_gemini(_w(tmp_path / "g.json", [{"id": "x", "messages": []}])) == []


# ---- markdown output --------------------------------------------------------

def test_markdown_filenames_sanitized_and_deduped():
    msgs = [p.ExportMessage("user", "hi")]
    convs = [
        p.ExportConversation("1", 'a/b:c*"?', "", msgs, source="claude"),
        p.ExportConversation("2", "same", "", msgs, source="claude"),
        p.ExportConversation("3", "same", "", msgs, source="claude"),
        p.ExportConversation("4", "///", "", msgs, source="claude"),
    ]
    out = p.conversations_to_markdown(convs, "imports")
    paths = [o["path"] for o in out]
    assert paths == ["imports/a_b_c.md", "imports/same.md", "imports/same_1.md", "imports/untitled.md"]
    assert all("/" not in x.split("imports/")[1] for x in paths)


def test_markdown_content_and_root_dest():
    c = p.ExportConversation("1", "T", "2024", [p.ExportMessage("user", "q"), p.ExportMessage("assistant", "a")],
                             model="m", source="chatgpt")
    (o,) = p.conversations_to_markdown([c], "")
    assert o["path"] == "T.md"
    assert o["content"].startswith("---\nsource: chatgpt")
    assert 'model: "m"' in o["content"] and "message_count: 2" in o["content"]
    assert "**You**" in o["content"] and "**ChatGPT**" in o["content"]


def test_long_title_truncated():
    assert len(p._sanitize_filename("x" * 500)) == 80
