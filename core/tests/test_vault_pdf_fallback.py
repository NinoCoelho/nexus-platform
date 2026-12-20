# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""PDF export fallback: helvetica + latin-1 sanitization when the TTFs are absent."""

import pytest

from platform_core import vault_pdf

# pt-BR accents, em-dash, curly quotes, ellipsis and emoji (non-latin-1).
_NOTE = """# Notas — Reunião de Planejamento

Ação e coração: você não é um pássaro, é o próprio voo.

- compromisso “sexta-feira” — confirmado
- 'orçamento' pendente…
- lançar 🚀 na próxima semana

> Anotação — importante: “olá” e ‘tchau’.
"""


@pytest.fixture
def fonts_dir(monkeypatch, tmp_path):
    return monkeypatch.setattr(vault_pdf, "FONTS_DIR", tmp_path / "fonts-que-nao-existe")


def test_resolve_fonts_falls_back_to_helvetica_without_ttfs(fonts_dir):
    assert vault_pdf._resolve_fonts() == (vault_pdf._FALLBACK_FONT, vault_pdf._FALLBACK_FONT)


def test_resolve_fonts_uses_inter_montserrat_when_installed(monkeypatch, tmp_path):
    fonts = tmp_path / "fonts"
    fonts.mkdir()
    (fonts / "Inter-Regular.ttf").touch()
    (fonts / "Montserrat-Regular.ttf").touch()
    monkeypatch.setattr(vault_pdf, "FONTS_DIR", fonts)
    assert vault_pdf._resolve_fonts() == (vault_pdf._H_FONT, vault_pdf._B_FONT)


def test_markdown_to_pdf_fallback_returns_pdf_bytes(fonts_dir):
    out = vault_pdf.markdown_to_pdf(_NOTE, title="Notas — Reunião")
    assert isinstance(out, bytes)
    assert out.startswith(b"%PDF")


def test_sanitize_fallback_text_keeps_accents_maps_typography_drops_emoji():
    sanitized = vault_pdf._sanitize_fallback_text("Ação — “você”… ‘não’ 🚀 ok")
    assert sanitized == "Ação - \"você\"... 'não'  ok"
