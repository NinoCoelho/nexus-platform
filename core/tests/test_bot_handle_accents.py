# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

from platform_core.server.project_store import _slugify, bot_handle_from_name


def test_handle_strips_accents():
    assert bot_handle_from_name("Corsário") == "corsario"
    assert bot_handle_from_name("Ação Ré") == "acao-re"
    assert bot_handle_from_name("Nico") == "nico"
    assert bot_handle_from_name("!!!") == "bot"


def test_project_slug_strips_accents():
    assert _slugify("Benefícios 2027") == "beneficios-2027"
