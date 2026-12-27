"""Apple's /usr/bin/git stub must not count as git without the Command Line Tools."""

import subprocess

import pytest

from platform_core import vault_history as vh


@pytest.mark.parametrize("rc,expected", [(0, True), (2, False)])
def test_macos_stub(monkeypatch, rc, expected):
    monkeypatch.setattr(vh.sys, "platform", "darwin")
    monkeypatch.setattr(vh.shutil, "which", lambda _name: "/usr/bin/git")
    calls = []

    def run(cmd, **_kw):
        calls.append(cmd[0])
        return subprocess.CompletedProcess(cmd, rc)

    monkeypatch.setattr(vh.subprocess, "run", run)
    assert vh._git_available() is expected
    assert calls == ["/usr/bin/xcode-select"]


def test_other_git_is_trusted(monkeypatch):
    monkeypatch.setattr(vh.shutil, "which", lambda _name: "/opt/homebrew/bin/git")
    monkeypatch.setattr(vh.subprocess, "run", lambda *_a, **_k: pytest.fail("must not run"))
    assert vh._git_available() is True
