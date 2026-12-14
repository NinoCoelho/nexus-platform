"""Suite-wide isolation of the real vault (``~/.nexus-platform/vault``).

Covers ``tests`` and ``tests_nexus``. ``home.vault_root()`` and the vault
subdirs derived from it honour ``$NEXUS_VAULT_DIR``.

Two layers:
* import time: some modules freeze vault paths in module constants
  (e.g. ``server/routes/dream.py``), so the env var must already point at a
  throwaway dir when pytest collects/imports them;
* per test: a fresh dir so tests don't see each other's vault state.
"""
from __future__ import annotations

import os
import tempfile

import pytest

_SESSION_VAULT = tempfile.mkdtemp(prefix="nexus-test-vault-")
os.environ["NEXUS_VAULT_DIR"] = _SESSION_VAULT


@pytest.fixture(autouse=True)
def _isolated_vault(tmp_path_factory, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(
        "NEXUS_VAULT_DIR", str(tmp_path_factory.mktemp("vault")),
    )
