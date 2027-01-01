"""The server sandbox receives the credentials a command names, and masks them."""

from __future__ import annotations

from pathlib import Path

import pytest

from nexus_platform_server import sandbox_secrets
from nexus_platform_server.sandbox_secrets import StreamMask, mask, referenced_secrets
from nexus_platform_server.terminal_dispatch import server_terminal
from nexus_platform_server.terminal_sandbox import ExecResult, TerminalPolicy, TerminalSandbox

VALUE = "https://user:s3cr3t@bridge.example/simplefin"


@pytest.fixture
def entitled(monkeypatch):
    monkeypatch.setattr(
        sandbox_secrets,
        "entitled_credential_values",
        lambda *_: {
            "NEXUS_PLATFORM_CRED_SIMPLEFIN_NINO": VALUE,
            "NEXUS_PLATFORM_CRED_OTHER": "another-value",
        },
    )


@pytest.mark.parametrize(
    "command",
    [
        'curl "$SIMPLEFIN_NINO/accounts"',
        "echo ${#SIMPLEFIN_NINO}",
        "python3 -c 'import os; os.environ[\"SIMPLEFIN_NINO\"]'",
    ],
)
def test_only_named_credentials(entitled, command):
    assert referenced_secrets(None, None, "u1", command) == {"SIMPLEFIN_NINO": VALUE}


def test_nothing_for_unnamed_or_partial(entitled):
    assert referenced_secrets(None, None, "u1", "env; echo $HOME $SIMPLEFIN_NINO_2 $MY_OTHER") == {}


def test_mask_and_stream_mask_across_chunks():
    secrets = {"SIMPLEFIN_NINO": VALUE}
    assert mask(f"a {VALUE} b".encode(), secrets) == b"a $SIMPLEFIN_NINO b"
    data = f"start {VALUE} end https".encode()
    for size in (1, 3, 7, len(data)):
        got: list[bytes] = []
        stream = StreamMask(secrets, lambda _, d, out=got: out.append(d))
        for i in range(0, len(data), size):
            stream("stdout", data[i:i + size])
        stream.flush()
        assert b"".join(got) == b"start $SIMPLEFIN_NINO end https"


class Docker:
    def __init__(self):
        self.execs: list[tuple] = []

    async def __call__(self, *args, timeout=None, env=None):
        if args[0] == "exec":
            self.execs.append((args, env))
            return 0, f"got {VALUE}\n".encode(), b""
        if args[0] == "inspect":
            return 0, b"true", b""
        return 0, b"", b""


async def test_exec_passes_env_by_name_and_masks_output(tmp_path: Path):
    docker = Docker()
    result = await TerminalSandbox(docker=docker).exec(
        user_id="u1", op_id="op", command="curl $SIMPLEFIN_NINO", cwd=None, timeout_s=5,
        workspace=tmp_path, policy=TerminalPolicy(), creds={"SIMPLEFIN_NINO": VALUE},
    )
    args, env = docker.execs[-1]
    assert env == {"SIMPLEFIN_NINO": VALUE}
    assert "SIMPLEFIN_NINO" in args and not any(VALUE in a for a in args)
    assert result.stdout == "got $SIMPLEFIN_NINO\n"


class Store:
    def insert_terminal_audit(self, **kw):
        self.command = kw["command"]


class Sandbox:
    container_name = staticmethod(lambda user_id: "c")

    async def available(self):
        return True

    async def exec(self, **kw):
        self.kw = kw
        return ExecResult(ok=True, exit_code=0)


async def test_server_terminal_resolves_credentials_and_ignores_args_env(entitled, tmp_path: Path):
    sandbox, store = Sandbox(), Store()
    resp = await server_terminal(
        sandbox=sandbox, store=store, user={"id": "u1", "home_path": str(tmp_path)},
        policy=TerminalPolicy(), confirmed=True, config=object(),
        args={"command": "curl $SIMPLEFIN_NINO", "env": {"NEXUS_TOKEN": "leak"}},
    )
    assert resp.status_code == 200
    assert sandbox.kw["creds"] == {"SIMPLEFIN_NINO": VALUE}
    assert store.command == "curl $SIMPLEFIN_NINO"


def test_prefixed_name_is_injected_under_the_spelling_used(entitled):
    command = 'echo "$NEXUS_PLATFORM_CRED_SIMPLEFIN_NINO"'
    assert referenced_secrets(None, None, "u1", command) == {"NEXUS_PLATFORM_CRED_SIMPLEFIN_NINO": VALUE}
    both = referenced_secrets(None, None, "u1", "echo $SIMPLEFIN_NINO $NEXUS_PLATFORM_CRED_SIMPLEFIN_NINO")
    assert both == {"SIMPLEFIN_NINO": VALUE, "NEXUS_PLATFORM_CRED_SIMPLEFIN_NINO": VALUE}
