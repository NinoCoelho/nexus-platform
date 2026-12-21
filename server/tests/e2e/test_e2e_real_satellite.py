# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""E2E with the REAL satellite BINARY (not the test WebSocket).

Real gateway and worker in a temp directory, FAKE LLM, and `nexus-satellite --headless`
paired through the same path as the product (`POST /api/satellite/pair` → pairing token →
hello). Covers what the fake-satellite tests don't: the app pairing (password → code → token), the real
relay, local `terminal` execution, refusal outside the allowed folders and revocation.

Opt-in: needs the compiled binary (`cd satellite/src-tauri && cargo build --release`);
without it the test is skipped. To point at another binary: `NEXUS_SATELLITE_BIN=/path`.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import subprocess
from pathlib import Path

import pytest

from test_e2e_satellite_degradation import _plan
from e2e_support import (
    PASSWORD,
    SEED,
    invite_and_accept,
    master_token,
    stream_chat,
    _start_gateway,
    _stop_gateway,
)

REPO = Path(__file__).resolve().parents[3]
BIN = Path(
    os.environ.get("NEXUS_SATELLITE_BIN")
    or REPO / "satellite/src-tauri/target/release/nexus-satellite"
)

pytestmark = pytest.mark.skipif(
    not BIN.exists(), reason=f"satellite binary not built: {BIN}"
)

MARK = "sat-real-ok-7f3a"


async def _connected(gw, token: str, want: bool) -> bool:
    async with gw.client(token) as u:
        for _ in range(60):
            r = await u.get("/api/satellite/onboarding")
            if r.json().get("connected") is want:
                return True
            await asyncio.sleep(0.25)
    return False


@pytest.mark.timeout(600)
def _audit(data_dir: Path) -> list[dict]:
    log = data_dir / "audit.log"
    assert log.exists(), "the satellite did not write audit.log"
    return [json.loads(line) for line in log.read_text().splitlines()]


async def test_real_satellite_pairs_runs_terminal_refuses_outside_and_revokes(tmp_path: Path):
    allowed = tmp_path / "allowed"
    outside = tmp_path / "outside"
    allowed.mkdir()
    outside.mkdir()
    gw = await _start_gateway(
        tmp_path, seed_skills=SEED, bridge_tools=["terminal", "filesystem"],
        tool_script=[
            {"tool": "terminal", "arguments": {
                "command": f"echo {MARK} > proof.txt && cat proof.txt", "cwd": str(allowed)}},
            {"content": "t1"},
            {"tool": "terminal", "arguments": {
                "command": "echo nope > leak.txt", "cwd": str(outside)}},
            {"content": "t2"},
        ],
    )
    sat: subprocess.Popen | None = None
    try:
        master = await master_token(gw)
        plan = await _plan(gw, master)  # no flag ⇒ satellite allowed
        token, _uid = await invite_and_accept(gw, master, "dev@corp.com", plan)

        # 1) the product path: the card generates the invite; the app pairs with it
        async with gw.client(token) as u:
            tk = (await u.post("/ext/reauth", json={"password": PASSWORD})).json()["ticket"]
            r = await u.post("/api/satellite/pair-code", json={"ticket": tk})
            assert r.status_code == 200, r.text
            invite = r.json()
        env = {**os.environ, "NEXUS_SATELLITE_CODE": invite["code"], "NEXUS_SATELLITE_STDERR": "1"}
        sat = subprocess.Popen(
            [str(BIN), "--headless", "--server", f"http://127.0.0.1:{gw.port}",
             "--data-dir", str(tmp_path / "satdata"), "--allow-dir", str(allowed),
             "--auto-approve"],
            env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        )
        assert await _connected(gw, token, True), "satellite did not connect to the relay"

        # 2) terminal inside the allowed folder: runs on the satellite machine
        async with gw.client(token) as u:
            frames, _ = await stream_chat(u, "rode", model="platform-test")
        blob = json.dumps(frames, ensure_ascii=False)
        assert MARK in blob, blob[:800]
        assert (allowed / "proof.txt").read_text().strip() == MARK

        # 3) outside the allowed folders: refused, nothing is written
        async with gw.client(token) as u:
            frames, _ = await stream_chat(u, "rode fora", model="platform-test")
        blob = json.dumps(frames, ensure_ascii=False)
        assert "path outside the allowed folders" in blob, blob[:800]
        assert not (outside / "leak.txt").exists(), "satellite executed outside the allowed folders"

        # 3b) local audit: write-ahead (start) + end for each call, even the refused one
        entries = _audit(tmp_path / "satdata")
        terminals = [e for e in entries if e["tool"] == "terminal"]
        by_call: dict[str, list[dict]] = {}
        for e in terminals:
            by_call.setdefault(e["call_id"], []).append(e)
        assert len(by_call) == 2, terminals
        for evs in by_call.values():
            assert [e["phase"] for e in evs] == ["start", "end"], evs  # every intent has an outcome
        ok_call, refused_call = sorted(by_call.values(), key=lambda evs: evs[0]["ts"])
        assert ok_call[1]["outcome"] == "ok" and ok_call[0]["mutable"] is True
        assert MARK in ok_call[0]["summary"] and ok_call[0]["decision"] == "approved_by_auto_approve_flag"
        assert refused_call[1]["outcome"] == "erro" and "leak.txt" in refused_call[0]["summary"]

        # 4) revoking on the server drops the satellite
        async with gw.client(token) as u:
            devs = (await u.get("/api/satellite/devices")).json()
            assert len(devs) == 1
            r = await u.delete(f"/api/satellite/devices/{devs[0]['device_id']}")
            assert r.status_code == 200, r.text
        assert await _connected(gw, token, False), "revoked satellite stayed connected"
    finally:
        if sat is not None and sat.poll() is None:
            sat.terminate()
            try:
                sat.wait(10)
            except subprocess.TimeoutExpired:
                sat.kill()
        await _stop_gateway(gw)


@pytest.mark.parametrize("mode", ["unattended", "read_only"])
async def test_real_satellite_headless_modes(tmp_path: Path, mode: str):
    """`--unattended`: runs with NO confirmation (no --auto-approve). `--read-only`: the terminal is
    refused locally. In both cases the decision is recorded in audit.log."""
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    gw = await _start_gateway(
        tmp_path, seed_skills=SEED, bridge_tools=["terminal", "filesystem"],
        tool_script=[
            {"tool": "terminal", "arguments": {
                "command": f"echo {MARK} > proof.txt && cat proof.txt", "cwd": str(allowed)}},
            {"content": "t1"},
        ],
    )
    sat: subprocess.Popen | None = None
    try:
        master = await master_token(gw)
        plan = await _plan(gw, master)
        token, _uid = await invite_and_accept(gw, master, "dev@corp.com", plan)
        async with gw.client(token) as u:
            tk = (await u.post("/ext/reauth", json={"password": PASSWORD})).json()["ticket"]
            invite = (await u.post("/api/satellite/pair-code", json={"ticket": tk})).json()
        flag = "--unattended" if mode == "unattended" else "--read-only"
        env = {**os.environ, "NEXUS_SATELLITE_CODE": invite["code"], "NEXUS_SATELLITE_STDERR": "1"}
        sat = subprocess.Popen(
            [str(BIN), "--headless", "--server", f"http://127.0.0.1:{gw.port}",
             "--data-dir", str(tmp_path / "satdata"), "--allow-dir", str(allowed), flag],
            env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        )
        assert await _connected(gw, token, True), "satellite did not connect to the relay"

        async with gw.client(token) as u:
            frames, _ = await stream_chat(u, "rode", model="platform-test")
            devs = (await u.get("/api/satellite/devices")).json()
        blob = json.dumps(frames, ensure_ascii=False)
        entries = _audit(tmp_path / "satdata")
        (dev,) = devs
        assert dev["read_only"] is (mode == "read_only") and dev["unattended"] is (mode == "unattended"), dev
        if mode == "unattended":
            assert MARK in blob, blob[:800]
            assert (allowed / "proof.txt").read_text().strip() == MARK
            assert [e["phase"] for e in entries] == ["start", "end"]
            assert entries[0]["decision"] == "unattended" and entries[1]["outcome"] == "ok"
        else:
            assert "read_only_device" in blob, blob[:800]
            assert not (allowed / "proof.txt").exists(), "ran in read-only mode"
            assert [e["phase"] for e in entries] == ["end"], entries  # refusal: nothing was started
            assert entries[0]["decision"] == "refused_read_only" and entries[0]["error_code"] == "read_only_device"
        assert all(e["mode"][mode] is True for e in entries)
    finally:
        if sat is not None and sat.poll() is None:
            sat.terminate()
            try:
                sat.wait(10)
            except subprocess.TimeoutExpired:
                sat.kill()
        await _stop_gateway(gw)


async def test_real_satellite_autonomous_profile_enforces_command_policy(tmp_path: Path):
    """`--profile autonomous --policy FILE`: what matches runs without a human; the rest is refused locally,
    with the list of what is allowed in the message, and audit.log records both decisions."""
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    policy = tmp_path / "policy.json"
    policy.write_text(json.dumps({"commands": {"allow": ["echo *"]}}))
    gw = await _start_gateway(
        tmp_path, seed_skills=SEED, bridge_tools=["terminal"],
        tool_script=[
            {"tool": "terminal", "arguments": {"command": f"echo {MARK}", "cwd": str(allowed)}},
            {"content": "t1"},
            {"tool": "terminal", "arguments": {"command": "cat /etc/hostname", "cwd": str(allowed)}},
            {"content": "t2"},
        ],
    )
    sat: subprocess.Popen | None = None
    try:
        master = await master_token(gw)
        plan = await _plan(gw, master)
        token, _uid = await invite_and_accept(gw, master, "dev@corp.com", plan)
        async with gw.client(token) as u:
            tk = (await u.post("/ext/reauth", json={"password": PASSWORD})).json()["ticket"]
            invite = (await u.post("/api/satellite/pair-code", json={"ticket": tk})).json()
        env = {**os.environ, "NEXUS_SATELLITE_CODE": invite["code"], "NEXUS_SATELLITE_STDERR": "1"}
        sat = subprocess.Popen(
            [str(BIN), "--headless", "--server", f"http://127.0.0.1:{gw.port}",
             "--data-dir", str(tmp_path / "satdata"), "--allow-dir", str(allowed),
             "--profile", "autonomous", "--policy", str(policy)],
            env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        )
        assert await _connected(gw, token, True), "satellite did not connect to the relay"

        async with gw.client(token) as u:
            ok_frames, _ = await stream_chat(u, "rode", model="platform-test")
            bad_frames, _ = await stream_chat(u, "rode outro", model="platform-test")
        assert MARK in json.dumps(ok_frames, ensure_ascii=False)
        bad = json.dumps(bad_frames, ensure_ascii=False)
        assert "command_not_allowed" in bad and "echo *" in bad, bad[:800]

        entries = _audit(tmp_path / "satdata")
        ran = [e for e in entries if e["tool"] == "terminal" and e["phase"] == "start"]
        refused = [e for e in entries if e["phase"] == "end" and e.get("decision") == "refused_policy"]
        assert len(ran) == 1 and ran[0]["decision"] == "unattended" and ran[0]["mode"]["unattended"] is True
        assert len(refused) == 1 and refused[0]["error_code"] == "command_not_allowed"
        assert not any("hostname" in e["summary"] for e in entries if e["phase"] == "start"), "the refused one must not have started"
    finally:
        if sat is not None and sat.poll() is None:
            sat.terminate()
            try:
                sat.wait(10)
            except subprocess.TimeoutExpired:
                sat.kill()
        await _stop_gateway(gw)


def test_headless_refuses_to_start_with_a_broken_or_missing_policy(tmp_path: Path):
    """Required but unusable policy = the satellite does not even start (fail closed, exit 2)."""
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    bad = tmp_path / "bad.json"
    bad.write_text("{ nope")
    for policy in (bad, tmp_path / "missing.json"):
        r = subprocess.run(
            [str(BIN), "--headless", "--data-dir", str(tmp_path / "d"), "--allow-dir", str(allowed),
             "--profile", "autonomous", "--policy", str(policy)],
            capture_output=True, text=True, timeout=30,
        )
        assert r.returncode == 2 and "invalid --policy" in r.stderr, (policy, r.returncode, r.stderr)
    r = subprocess.run([str(BIN), "--headless", "--profile", "autonomous", "--data-dir", str(tmp_path / "d")],
                       capture_output=True, text=True, timeout=30)
    assert r.returncode == 2 and "requires at least one allowed folder" in r.stderr, r.stderr


async def test_real_satellite_pinned_scripts_full_owner_approval_flow(tmp_path: Path):
    """Agent creates a script → refused → the OWNER approves via CLI (reviewed hash) → runs the immutable copy →
    edited afterwards, it is refused again. The satellite data folder is inaccessible to the agent."""
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    data = allowed / ".sat"  # ON PURPOSE inside the allowed folder: the filesystem must not be able to touch it
    script = allowed / "job.sh"
    body = f'#!/bin/sh\necho {MARK} "$@"\n'
    policy = tmp_path / "policy.json"
    policy.write_text(json.dumps({"commands": {"allow": ["echo *"]}}))
    run = {"tool": "terminal", "arguments": {"command": f"{script} a b", "cwd": str(allowed)}}
    gw = await _start_gateway(
        tmp_path, seed_skills=SEED, bridge_tools=["terminal", "filesystem"],
        tool_script=[
            {"tool": "filesystem", "arguments": {"action": "write", "path": str(script), "content": body}},
            {"content": "t1"},
            run, {"content": "t2"},                                  # 2) not approved
            run, {"content": "t3"},                                  # 3) approved: runs
            run, {"content": "t4"},                                  # 4) editado: recusado
            {"tool": "filesystem", "arguments": {"action": "read", "path": str(data / "scripts.json")}},
            {"content": "t5"},                                       # 5) data folder: denied
        ],
    )
    sat: subprocess.Popen | None = None

    def cli(*a: str) -> subprocess.CompletedProcess:
        return subprocess.run([str(BIN), *a, "--data-dir", str(data)], capture_output=True, text=True, timeout=30)

    try:
        master = await master_token(gw)
        plan = await _plan(gw, master)
        token, _uid = await invite_and_accept(gw, master, "dev@corp.com", plan)
        async with gw.client(token) as u:
            tk = (await u.post("/ext/reauth", json={"password": PASSWORD})).json()["ticket"]
            invite = (await u.post("/api/satellite/pair-code", json={"ticket": tk})).json()
        env = {**os.environ, "NEXUS_SATELLITE_CODE": invite["code"], "NEXUS_SATELLITE_STDERR": "1"}
        sat = subprocess.Popen(
            [str(BIN), "--headless", "--server", f"http://127.0.0.1:{gw.port}", "--data-dir", str(data),
             "--allow-dir", str(allowed), "--profile", "autonomous", "--policy", str(policy)],
            env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        )
        assert await _connected(gw, token, True), "satellite did not connect to the relay"

        async def chat(msg: str) -> str:
            async with gw.client(token) as u:
                frames, _ = await stream_chat(u, msg, model="platform-test")
            return json.dumps(frames, ensure_ascii=False)

        assert "t1" in await chat("cria o script")
        assert script.read_text() == body
        sha = hashlib.sha256(body.encode()).hexdigest()

        # 2) the agent tries to run: refused, with the exact instruction for the owner
        out = await chat("roda")
        assert "script_not_approved" in out and sha in out and "--approve-script" in out, out[:900]
        assert MARK not in out.replace(sha, "")
        listing = cli("--list-scripts").stdout
        assert f"PENDING\t{sha}\t{script.resolve()}" in listing, listing

        # the owner reviews: 1st step only SHOWS (exit 3), nothing is approved
        review = cli("--approve-script", str(script))
        assert review.returncode == 3 and MARK in review.stdout and sha in review.stderr
        assert "APPROVED" not in cli("--list-scripts").stdout
        # 2º passo: aprova exatamente o hash revisado
        ok = cli("--approve-script", str(script), "--sha256", sha)
        assert ok.returncode == 0 and f"APPROVED {sha}" in ok.stdout, (ok.stdout, ok.stderr)
        copy = data / "approved" / sha
        assert copy.read_text() == body and (copy.stat().st_mode & 0o777) == 0o500

        # 3) now it runs — the approved COPY, with the arguments, without any confirmation
        out = await chat("roda de novo")
        assert f"{MARK} a b" in out, out[:900]

        # 4) the agent edits the script: the approval no longer holds
        script.write_text(body + "echo pwned\n")
        out = await chat("roda editado")
        assert "script_changed" in out and "pwned" not in out.replace("echo pwned", ""), out[:900]
        assert not any("pwned" == ln for ln in out.split()), "the edited content must not have run"

        # 5) the agent does not reach the data folder (approvals/audit) through the file tools
        out = await chat("lê as aprovações")
        assert "path outside the allowed folders" in out, out[:900]

        entries = _audit(data)
        decisions = [(e["phase"], e.get("decision")) for e in entries if e.get("tool") == "terminal"]
        assert ("start", "pinned_script") in decisions
        assert ("end", "refused_script_not_approved") in decisions and ("end", "refused_script_changed") in decisions
        ran = next(e for e in entries if e.get("decision") == "pinned_script")
        assert ran["script"]["sha256"] == sha and ran["script"]["path"] == str(script.resolve())
        owner = [e for e in entries if e["phase"] == "owner"]
        assert [(e["event"], e["via"]) for e in owner] == [("script_approved", "cli")]
    finally:
        if sat is not None and sat.poll() is None:
            sat.terminate()
            try:
                sat.wait(10)
            except subprocess.TimeoutExpired:
                sat.kill()
        await _stop_gateway(gw)


@pytest.mark.timeout(600)
async def test_real_satellite_survives_access_expiry_via_refresh_and_rotates_on_disk(
    tmp_path: Path, monkeypatch
):
    """Tier B with the real binary: access of 2 s ⇒ every connection goes through refresh; the satellite
    restarts without a code using the stored refresh (0600), which runs on every renewal."""
    monkeypatch.setenv("NEXUS_SATELLITE_ACCESS_TTL_S", "2")
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    gw = await _start_gateway(tmp_path, seed_skills=SEED, bridge_tools=["terminal"])
    sat: subprocess.Popen | None = None
    cred = tmp_path / "satdata" / "device-token.json"

    def _launch(code: str | None) -> subprocess.Popen:
        env = {**os.environ, "NEXUS_SATELLITE_STDERR": "1"}
        if code:
            env["NEXUS_SATELLITE_CODE"] = code
        return subprocess.Popen(
            [str(BIN), "--headless", "--server", f"http://127.0.0.1:{gw.port}",
             "--data-dir", str(tmp_path / "satdata"), "--allow-dir", str(allowed),
             "--persist-token", "--auto-approve"],
            env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        )

    def _stored() -> dict:
        raw = next(iter(json.loads(cred.read_text()).values()))
        assert raw.startswith("{"), "credential in the old format: the refresh was not adopted"
        return json.loads(raw)

    try:
        master = await master_token(gw)
        plan = await _plan(gw, master)
        token, _uid = await invite_and_accept(gw, master, "refresh-e2e@corp.com", plan)
        async with gw.client(token) as u:
            tk = (await u.post("/ext/reauth", json={"password": PASSWORD})).json()["ticket"]
            invite = (await u.post("/api/satellite/pair-code", json={"ticket": tk})).json()

        sat = _launch(invite["code"])
        assert await _connected(gw, token, True), "satellite did not connect"
        first = _stored()
        assert cred.stat().st_mode & 0o777 == 0o600

        # kills the process, lets the access (2 s) expire and starts WITHOUT a code: only the stored refresh
        sat.terminate()
        sat.wait(10)
        assert await _connected(gw, token, False)
        await asyncio.sleep(3)
        sat = _launch(None)
        assert await _connected(gw, token, True), "did not reconnect using the stored refresh"
        second = _stored()
        assert second["r"] != first["r"], "the refresh did not rotate on disk"
        assert second["a"] != first["a"]

        # revocation still drops it (the refresh dies too)
        async with gw.client(token) as u:
            devs = (await u.get("/api/satellite/devices")).json()
            assert (await u.delete(f"/api/satellite/devices/{devs[0]['device_id']}")).status_code == 200
        assert await _connected(gw, token, False)
    finally:
        if sat is not None and sat.poll() is None:
            sat.terminate()
            try:
                sat.wait(10)
            except subprocess.TimeoutExpired:
                sat.kill()
        await _stop_gateway(gw)


@pytest.mark.timeout(600)
async def test_real_satellite_verifies_gateway_signatures_and_refuses_a_wrong_pin(tmp_path: Path):
    """Tier C with the real binary: the pin comes from pairing; a legitimate command runs (signature really
    verified); with a tampered pin everything is refused and audited; `--allow-unsigned` is an explicit decision."""
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    gw = await _start_gateway(
        tmp_path, seed_skills=SEED, bridge_tools=["terminal"],
        tool_script=[
            {"tool": "terminal", "arguments": {"command": f"echo {MARK} > a.txt && cat a.txt", "cwd": str(allowed)}},
            {"content": "t1"},
            {"tool": "terminal", "arguments": {"command": "echo wrong > b.txt", "cwd": str(allowed)}},
            {"content": "t2"},
            {"tool": "terminal", "arguments": {"command": "echo off > c.txt", "cwd": str(allowed)}},
            {"content": "t3"},
        ],
    )
    sat: subprocess.Popen | None = None
    data = tmp_path / "satdata"

    def _launch(code: str | None, *extra: str) -> subprocess.Popen:
        env = {**os.environ, "NEXUS_SATELLITE_STDERR": "1"}
        if code:
            env["NEXUS_SATELLITE_CODE"] = code
        return subprocess.Popen(
            [str(BIN), "--headless", "--server", f"http://127.0.0.1:{gw.port}", "--data-dir", str(data),
             "--allow-dir", str(allowed), "--persist-token", "--auto-approve", *extra],
            env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        )

    def _stop() -> None:
        nonlocal sat
        if sat is not None and sat.poll() is None:
            sat.terminate()
            try:
                sat.wait(10)
            except subprocess.TimeoutExpired:
                sat.kill()

    try:
        master = await master_token(gw)
        plan = await _plan(gw, master)
        token, _uid = await invite_and_accept(gw, master, "sig-e2e@corp.com", plan)
        async with gw.client(token) as u:
            tk = (await u.post("/ext/reauth", json={"password": PASSWORD})).json()["ticket"]
            invite = (await u.post("/api/satellite/pair-code", json={"ticket": tk})).json()

        sat = _launch(invite["code"], "--require-signed")
        assert await _connected(gw, token, True), "satellite did not connect"
        settings = json.loads((data / "settings.json").read_text())
        assert settings["server_key"]["kid"], "the gateway key pin was not written at pairing"

        # 1) legitimate command: signature really verified (and the first call goes through the nonce)
        async with gw.client(token) as u:
            frames, _ = await stream_chat(u, "rode", model="platform-test")
        assert MARK in json.dumps(frames, ensure_ascii=False)
        assert (allowed / "a.txt").read_text().strip() == MARK

        # 2) pin tampered on disk (other key, same kid): everything refused, nothing runs
        _stop()
        assert await _connected(gw, token, False)
        settings["server_key"]["key"] = "A" * 43  # 32 zero bytes in base64url: not the gateway key
        (data / "settings.json").write_text(json.dumps(settings))
        sat = _launch(None, "--require-signed")
        assert await _connected(gw, token, True)
        async with gw.client(token) as u:
            frames, _ = await stream_chat(u, "rode errado", model="platform-test")
        blob = json.dumps(frames, ensure_ascii=False)
        assert "command refused" in blob and "signature" in blob, blob[:800]
        assert not (allowed / "b.txt").exists(), "executed a command with a non-matching signature"
        refused = [e for e in _audit(data) if e.get("decision") == "refused_signature"]
        assert refused and all(e["phase"] == "end" for e in refused), refused  # never got to 'start'

        # 3) --allow-unsigned: the owner explicitly accepts the risk and the command runs
        _stop()
        assert await _connected(gw, token, False)
        sat = _launch(None, "--allow-unsigned")
        assert await _connected(gw, token, True)
        async with gw.client(token) as u:
            frames, _ = await stream_chat(u, "rode sem", model="platform-test")
        assert (allowed / "c.txt").read_text().strip() == "off"
    finally:
        _stop()
        await _stop_gateway(gw)
