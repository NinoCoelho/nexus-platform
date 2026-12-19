# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Analyze scripts that try the network fail with an actionable hint."""

from platform_core.tools._sandbox import NETWORK_HINT, run_sandbox

CTX = {"rows": [{"a": 1}], "field_specs": [{"name": "a", "type": "BIGINT"}],
       "row_count": 1, "row_count_loaded": 1, "truncated": False}


def test_url_in_failing_script_gets_hint():
    res = run_sandbox("duckdb.sql(\"select * from read_csv('https://nao-existe.invalid/x.csv')\").show()", CTX)
    assert res["ok"] is False and res["hint"] == NETWORK_HINT
    assert "http_call" in res["hint"] and "save_to" in res["hint"]


def test_plain_failure_has_no_hint():
    res = run_sandbox("raise ValueError('x')", CTX)
    assert res["ok"] is False and "hint" not in res


def test_success_has_no_hint():
    res = run_sandbox("print(len(t))  # https://ok.example mencionado só em comentário", CTX)
    assert res["ok"] is True and "hint" not in res
