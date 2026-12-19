# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Catálogos pt-BR/en/es com as mesmas chaves + resolução do idioma por usuário."""

from __future__ import annotations

import tomllib
from pathlib import Path
from types import SimpleNamespace

import pytest

from platform_core import i18n
from platform_core.server.deps import get_locale

_LOCALES = Path(i18n.__file__).parent / "locales"


def _keys(node, prefix=""):
    out = set()
    for k, v in node.items():
        out |= _keys(v, f"{prefix}{k}.") if isinstance(v, dict) else {f"{prefix}{k}"}
    return out


def _load(name):
    return tomllib.loads((_LOCALES / f"{name}.toml").read_text(encoding="utf-8"))


def test_all_catalogs_have_the_same_keys():
    ref = _keys(_load("en"))
    for lang in ("pt-BR", "es"):
        got = _keys(_load(lang))
        assert got == ref, (lang, ref ^ got)


def test_placeholders_match_across_catalogs():
    import string

    def fields(s):
        return {f for _, f, _, _ in string.Formatter().parse(s) if f}

    en = _load("en")

    def walk(a, b, path=""):
        for k, v in a.items():
            if isinstance(v, dict):
                walk(v, b[k], f"{path}{k}.")
            else:
                assert fields(v) == fields(b[k]), f"{path}{k}"

    for lang in ("pt-BR", "es"):
        walk(en, _load(lang))


def test_spanish_is_supported():
    assert "es" in i18n.SUPPORTED_LANGUAGES
    assert i18n.normalize("es-MX") == "es"
    assert i18n.t("errors.sessions.not_found", "es") == "Sesión no encontrada"


@pytest.mark.parametrize("acct,core", [("pt", "pt-BR"), ("en", "en"), ("es", "es")])
def test_account_mapping(acct, core):
    assert i18n.from_account(acct) == core


def test_account_mapping_rejects_invalid():
    assert i18n.from_account("fr") is None and i18n.from_account("") is None
    assert i18n.from_account(None) is None


@pytest.fixture(autouse=True)
def _reset(monkeypatch):
    monkeypatch.setattr(i18n, "_account_language", None)


def _req(headers, cfg_lang="en"):
    cfg = SimpleNamespace(ui=SimpleNamespace(language=cfg_lang))
    app = SimpleNamespace(state=SimpleNamespace(mutable_state={"cfg": cfg}))
    return SimpleNamespace(headers={k.lower(): v for k, v in headers.items()}, app=app)


def test_header_wins_over_cfg():
    assert get_locale(_req({"X-Nexus-Lang": "es"}, "pt-BR")) == "es"


def test_invalid_header_ignored():
    assert get_locale(_req({"X-Nexus-Lang": "zz"}, "pt-BR")) == "pt-BR"
    assert get_locale(_req({}, "en")) == "en"


def test_cfg_then_default():
    assert get_locale(_req({}, None)) == "en"


def test_background_turns_use_last_seen_account_language():
    assert i18n.remember_account_language("pt") == "pt-BR"
    assert i18n.remember_account_language("zz") is None
    assert i18n.account_language() == "pt-BR"  # inválido não sobrescreve
    assert i18n.effective_language("en") == "pt-BR"
    assert get_locale(_req({}, "en")) == "pt-BR"
    assert get_locale(_req({"X-Nexus-Lang": "es"}, "en")) == "es"  # header vence


async def test_middleware_records_header():
    from platform_core.server.app import AccountLanguageMiddleware

    async def inner(scope, receive, send):
        pass

    await AccountLanguageMiddleware(inner)(
        {"type": "http", "headers": [(b"x-nexus-lang", b"es")]}, None, None
    )
    assert i18n.account_language() == "es"
