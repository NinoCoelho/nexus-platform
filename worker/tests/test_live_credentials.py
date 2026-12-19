# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

import os

from nexus_platform_worker.live_credentials import apply_credentials


def test_aplica_e_remove_so_o_prefixo(monkeypatch):
    monkeypatch.setenv("OUTRA_VAR", "fica")
    monkeypatch.setenv("NEXUS_PLATFORM_CRED_VELHA", "x")
    out = apply_credentials({"NEXUS_PLATFORM_CRED_NOVA": "v", "NAO_PREFIXO": "ignora"})
    assert out == {"set": 1, "removed": 1}
    assert os.environ["NEXUS_PLATFORM_CRED_NOVA"] == "v"
    assert "NEXUS_PLATFORM_CRED_VELHA" not in os.environ
    assert os.environ["OUTRA_VAR"] == "fica"
    assert "NAO_PREFIXO" not in os.environ
    monkeypatch.delenv("NEXUS_PLATFORM_CRED_NOVA", raising=False)
