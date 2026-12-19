# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""brand-kit skill: default fallback, per-client profile override, validation."""
import importlib.util
import json
from pathlib import Path

import pytest

_SPEC = importlib.util.spec_from_file_location(
    "brand", Path(__file__).resolve().parent.parent / "skills" / "brand-kit" / "scripts" / "brand.py")
brand = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(brand)


@pytest.fixture(autouse=True)
def _home(tmp_path, monkeypatch):
    monkeypatch.setenv("NEXUS_BRAND_HOME", str(tmp_path))
    monkeypatch.delenv("NEXUS_BRAND", raising=False)
    return tmp_path


def _profile(home, name, data):
    d = home / "brands" / name
    d.mkdir(parents=True)
    (d / "brand.json").write_text(json.dumps(data))


def test_default_is_valid_and_used_without_profile():
    b, src = brand.resolve()
    assert src == "built-in default"
    assert brand.validate(b) == ([], [])


def test_profile_overrides_key_by_key(_home):
    _profile(_home, "acme", {"name": "Acme", "colors": {"primary": "#0A2540"}})
    b, src = brand.resolve("acme")
    assert "acme" in src
    assert b["colors"]["primary"] == "#0A2540"
    assert b["colors"]["accent"] == brand.load_default()["colors"]["accent"]  # inherited


def test_active_file_selects_profile_and_default_name_resets(_home):
    _profile(_home, "acme", {"colors": {"primary": "#0A2540"}})
    (_home / "brands" / "active").write_text("acme\n")
    assert brand.resolve()[0]["colors"]["primary"] == "#0A2540"
    assert brand.resolve("default")[1] == "built-in default"


def test_validate_rejects_bad_hex_and_warns_low_contrast():
    b = brand.load_default()
    b["colors"]["primary"] = "blue"
    assert brand.validate(b)[0]
    b["colors"]["primary"] = "#CCCCCC"
    errors, warns = brand.validate(b)
    assert not errors and warns


def test_missing_profile_and_bad_slug_exit(_home):
    with pytest.raises(SystemExit):
        brand.resolve("nope")
    with pytest.raises(SystemExit):
        brand.profile_path("../evil")


def test_tokens_strip_hash():
    out = json.loads(brand.tokens(brand.load_default(), "json"))
    assert out["colors"]["primary"] == "1F3A5F"
