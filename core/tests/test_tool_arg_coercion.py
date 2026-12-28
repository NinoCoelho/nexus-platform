"""Models sometimes send object/array tool arguments as JSON strings."""
import json

import pytest

from platform_core import vault_datatable
from platform_core.agent._loom_bridge.registry import _SimpleToolHandler
from platform_core.agent.llm import ToolSpec
from platform_core.tools.datatable_tool import DATATABLE_MANAGE_TOOL, handle_datatable_tool

PATH = "data/eventos.md"


async def _call(spec: ToolSpec, fn, args: dict) -> dict:
    return json.loads((await _SimpleToolHandler(spec, fn).invoke(args)).to_text())


async def _datatable(args: dict) -> dict:
    return await _call(DATATABLE_MANAGE_TOOL, handle_datatable_tool, args)


@pytest.fixture
def table(tmp_path, monkeypatch):
    monkeypatch.setenv("NEXUS_VAULT_DIR", str(tmp_path))
    vault_datatable.create_table(PATH, {"fields": [{"name": "ordem", "kind": "text"}]})


async def test_only_object_and_array_params_are_decoded():
    spec = ToolSpec(name="t", description="", parameters={"type": "object", "properties": {
        "obj": {"type": "object"}, "arr": {"type": "array"}, "text": {"type": "string"},
        "bad": {"type": "object"}, "wrong": {"type": "array"},
    }})
    args = {"obj": '{"a": 1}', "arr": "[1]", "text": '{"a": 1}', "bad": '{"a": ', "wrong": '{"a": 1}'}
    original = dict(args)

    got = await _call(spec, json.dumps, args)

    assert got == {**original, "obj": {"a": 1}, "arr": [1]}
    assert args == original


async def test_datatable_accepts_stringified_row_rows_and_where(table):
    one = await _datatable({"action": "add_row", "path": PATH, "row": '{"ordem": "OI396"}'})
    many = await _datatable({"action": "add_rows", "path": PATH, "rows": '[{"ordem": "OI385"}]'})
    found = await _datatable({"action": "find_rows", "path": PATH, "where": '{"ordem": "OI385"}'})

    assert one["ok"] and many["count"] == 1
    assert [r["ordem"] for r in found["rows"]] == ["OI385"]


@pytest.mark.parametrize(("args", "expected"), [
    ({"action": "add_row", "row": '{"ordem": '}, "`row` must be a JSON object, got a string that is not valid JSON"),
    ({"action": "add_row", "changes": {}}, "`row` is required for add_row; unknown parameter(s): `changes`"),
    ({"action": "update_row", "row_id": "x", "row": [1]}, "`row` must be a JSON object, got array"),
    ({"action": "add_rows", "rows": "nope"}, "`rows` must be a JSON array, got a string that is not valid JSON"),
])
async def test_errors_say_what_was_received(table, args, expected):
    got = await _datatable({**args, "path": PATH})

    assert got == {"ok": False, "error": expected}
