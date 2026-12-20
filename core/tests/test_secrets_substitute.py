"""Tool-boundary ``$NAME`` substitution (platform_core.secrets_substitute)."""

from __future__ import annotations

import logging

import pytest

from platform_core import secrets, secrets_substitute as sub


@pytest.fixture(autouse=True)
def _isolated_secrets(tmp_path, monkeypatch):
    monkeypatch.setattr(secrets, "SECRETS_PATH", tmp_path / "secrets.toml")
    for k in ("API_TOKEN", "OTHER_KEY", "MISSING_ONE", "NEXUS_PLATFORM_CRED_GRANTED"):
        monkeypatch.delenv(k, raising=False)


def test_substitutes_in_plain_string(monkeypatch):
    monkeypatch.setenv("API_TOKEN", "s3cr3t")
    assert sub.resolve("Bearer $API_TOKEN") == "Bearer s3cr3t"


def test_nested_dict_and_list_are_walked(monkeypatch):
    monkeypatch.setenv("API_TOKEN", "tok")
    args = {"headers": {"Authorization": "Bearer $API_TOKEN"}, "items": ["a", "$API_TOKEN", 3, None]}
    out = sub.resolve(args)
    assert out == {"headers": {"Authorization": "Bearer tok"}, "items": ["a", "tok", 3, None]}


def test_input_is_not_mutated(monkeypatch):
    monkeypatch.setenv("API_TOKEN", "tok")
    args = {"h": ["$API_TOKEN"]}
    sub.resolve(args)
    assert args == {"h": ["$API_TOKEN"]}


def test_missing_secret_left_literal_and_reported():
    out = sub.resolve({"u": "x/$MISSING_ONE/y"})
    assert out == {"u": "x/$MISSING_ONE/y"}
    assert sub.unresolved(out) == ["MISSING_ONE"]


def test_lowercase_and_partial_names_untouched(monkeypatch):
    monkeypatch.setenv("API_TOKEN", "tok")
    assert sub.resolve("/path/$thing and $1 and $") == "/path/$thing and $1 and $"
    # Non-secret values and non-strings pass through
    assert sub.resolve(42) == 42
    assert sub.resolve(True) is True


def test_multiple_placeholders_same_string(monkeypatch):
    monkeypatch.setenv("API_TOKEN", "A")
    monkeypatch.setenv("OTHER_KEY", "B")
    assert sub.resolve("$API_TOKEN:$OTHER_KEY:$API_TOKEN") == "A:B:A"


def test_value_containing_placeholder_is_not_resubstituted(monkeypatch):
    monkeypatch.setenv("API_TOKEN", "$OTHER_KEY")
    monkeypatch.setenv("OTHER_KEY", "boom")
    assert sub.resolve("$API_TOKEN") == "$OTHER_KEY"


def test_value_with_regex_backrefs_is_inserted_verbatim(monkeypatch):
    monkeypatch.setenv("API_TOKEN", r"p\1\g<0>$$")
    assert sub.resolve("k=$API_TOKEN") == r"k=p\1\g<0>$$"


def test_store_fallback_and_env_precedence(monkeypatch):
    secrets.set("API_TOKEN", "from-file")
    assert sub.resolve("$API_TOKEN") == "from-file"
    monkeypatch.setenv("API_TOKEN", "from-env")
    assert sub.resolve("$API_TOKEN") == "from-env"


def test_platform_granted_credential_resolves(monkeypatch):
    monkeypatch.setenv("NEXUS_PLATFORM_CRED_GRANTED", "granted-val")
    assert sub.resolve("$GRANTED") == "granted-val"


def test_empty_env_value_treated_as_missing(monkeypatch):
    monkeypatch.setenv("API_TOKEN", "")
    assert sub.resolve("$API_TOKEN") == "$API_TOKEN"


def test_unresolved_dedupes_preserving_order_and_walks_structures():
    val = {"a": "$ZED $ALPHA", "b": ["$ALPHA", {"c": "$ZED"}], "n": 1}
    assert sub.unresolved(val) == ["ZED", "ALPHA"]
    assert sub.unresolved("nothing here") == []


def test_unresolved_after_resolve_hides_resolved(monkeypatch):
    monkeypatch.setenv("API_TOKEN", "t")
    out = sub.resolve({"a": "$API_TOKEN", "b": "$MISSING_ONE"})
    assert sub.unresolved(out) == ["MISSING_ONE"]


def test_resolve_does_not_log_secret_values(monkeypatch, caplog):
    monkeypatch.setenv("API_TOKEN", "super-secret-value")
    with caplog.at_level(logging.DEBUG):
        sub.resolve({"h": "Bearer $API_TOKEN"})
    assert "super-secret-value" not in caplog.text
