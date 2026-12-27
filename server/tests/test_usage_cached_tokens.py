# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Input tokens read from the provider's prompt cache: parsed, stored, summed, migrated."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from nexus_platform_server.classifier import ContextAnalyzer
from nexus_platform_server.db import PlatformStore
from nexus_platform_server.llm_proxy_accounting import cached_input_tokens
from nexus_platform_server.policies import _last_user_text
from platform_core import turn_note


@pytest.mark.parametrize(("usage", "expected"), [
    ({"prompt_tokens": 9, "prompt_tokens_details": {"cached_tokens": 7}}, 7),
    ({"cache_read_input_tokens": 5}, 5),
    ({"prompt_tokens_details": None}, 0),
    ({"prompt_tokens_details": {"cached_tokens": None}}, 0),
    ({"prompt_tokens_details": {"cached_tokens": "x"}}, 0),
    ({}, 0),
])
def test_what_providers_report(usage: dict, expected: int) -> None:
    assert cached_input_tokens(usage) == expected


def test_stored_and_summed(tmp_path: Path) -> None:
    store = PlatformStore(tmp_path / "p.db")
    store.insert_usage("u1", "llm", "m", 100, 5, 0.1, cached_input_tokens=80)
    store.insert_usage("u1", "llm", "m", 100, 5, 0.1)
    assert store.usage_summary()["rows"][0]["cached_input_tokens"] == 80
    assert store.usage_by_model_strategy()["rows"][0]["cached_input_tokens"] == 80


def test_existing_database_gains_the_column(tmp_path: Path) -> None:
    path = tmp_path / "p.db"
    PlatformStore(path).insert_usage("u1", "llm", "m", 100, 5, 0.1)
    with sqlite3.connect(path) as raw:
        raw.execute("ALTER TABLE usage_events DROP COLUMN cached_input_tokens")
    row = PlatformStore(path).usage_summary()["rows"][0]
    assert (row["input_tokens"], row["cached_input_tokens"]) == (100, 0)


def test_routing_does_not_read_the_per_call_note() -> None:
    noted = f"continue{turn_note._OPEN}UTC 10:00{turn_note._CLOSE}"
    messages = [{"role": "user", "content": noted}]
    assert _last_user_text(messages) == "continue"
    assert ContextAnalyzer.select_text(messages) == "continue"
