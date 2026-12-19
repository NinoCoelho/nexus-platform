# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Corrida sweep-terminate × ensure-spawn — causa raiz do flake
``test_worker_idle_eviction_respects_open_streams`` (modos 401/402).

``_sweep_once`` evicta com ``await self._terminate(handle)`` (o drain cede o
loop por até ~10s) e SÓ DEPOIS ``await self._cleanup(handle)``. No meio desse
await, um ``ensure(user_id)`` vê o handle morto, faz cleanup FORA do
single-flight e spawna um worker NOVO (mesmo uds/pid path). Quando o sweep
retoma, o cleanup do handle VELHO apaga o registro do NOVO, o lock e os
caminhos do novo — worker vivo fora do registry: ``get_by_token`` falha
("invalid instance token", modo 401), listing não o mostra, pid file ausente.

Determinístico: proc/handle falsos controlam a ordem; o ``_terminate`` fake
marca a morte e SUSPENDE no meio do drain até o teste rodar o ``ensure``.
Sem sleeps.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest

from nexus_platform_server.config import PlatformConfig
from nexus_platform_server.supervisor import WorkerHandle, WorkerSupervisor


class _FakeProc:
    def __init__(self, pid: int) -> None:
        self.pid = pid
        self._rc: int | None = None

    def poll(self) -> int | None:
        return self._rc


class _FakeStore:
    def get_user(self, user_id: str):
        return {"id": user_id, "home_path": "/tmp/nx-home"}

    def get_plan(self, plan_id: str):
        return None

    def disabled_skills(self, user_id: str) -> list[str]:
        return []

    def resolve_credentials_for_user(self, user):
        return []


def _config(tmp_path: Path) -> PlatformConfig:
    return PlatformConfig(
        data_dir=tmp_path,
        gateway_base_url="http://127.0.0.1:18999",
        jwt_ttl_minutes=30,
        worker_idle_secs=0,  # evicta na primeira varredura (determinístico)
        worker_cap=16,
        spawn_timeout_secs=10,
        sweep_secs=30,
        seed_skills=None,
        bridge_tools=[],
        default_model=None,
        models={},
    )


def _handle(uid: str, pid: int, ipc_dir: Path, token: str) -> WorkerHandle:
    return WorkerHandle(
        user_id=uid,
        proc=_FakeProc(pid),
        token=token,
        uds_path=str(ipc_dir / f"{uid}.sock"),
        log_path=str(ipc_dir / f"{uid}.log"),
        client=object(),  # type: ignore[arg-type] — nunca usado nestes caminhos
        started_at=0.0,
    )


def _write_spawn_files(handle: WorkerHandle, ipc_dir: Path) -> None:
    """Os efeitos de _spawn que a corrida ameaça: pid file + socket no disco."""
    (ipc_dir / f"{handle.user_id}.pid").write_text(str(handle.proc.pid), encoding="utf-8")
    (ipc_dir / f"{handle.user_id}.sock").write_bytes(b"")


async def _race_fixture(sup: WorkerSupervisor, ipc_dir: Path):
    """Sweep evicta o worker velho; DURANTE o await do terminate, ensure()
    spawna o novo; o sweep então roda o cleanup do handle velho."""
    old = _handle("u1", 111, ipc_dir, "tok-old")
    sup._workers["u1"] = old
    _write_spawn_files(old, ipc_dir)

    died = asyncio.Event()
    go = asyncio.Event()

    async def fake_terminate(handle: WorkerHandle) -> None:
        handle.proc._rc = -15  # morre durante o drain (SIGTERM)
        died.set()  # sinaliza o MEIO do terminate
        await go.wait()  # fica suspenso — o await que abre a corrida

    sup._terminate = fake_terminate  # type: ignore[method-assign]

    async def fake_busy(handle: WorkerHandle) -> bool:
        return False  # sem turno ativo → evicta

    import nexus_platform_server.supervisor as sup_mod

    sup_mod.busy_with_turn = fake_busy

    # O spawn é fakeado (a corrida está no par terminate/cleanup × ensure) —
    # registro do novo + pid/uds em disco, exatamente os efeitos que o
    # cleanup do velho não pode destruir. NUNCA um subprocesso real aqui.
    async def fake_spawn(uid: str) -> WorkerHandle:
        handle = _handle(uid, 222, ipc_dir, "tok-new")
        sup._workers[uid] = handle
        _write_spawn_files(handle, ipc_dir)
        return handle

    sup._spawn = fake_spawn  # type: ignore[method-assign]

    return old, died, go


@pytest.mark.timeout(30)
async def test_sweep_cleanup_never_kills_the_fresh_spawn(tmp_path: Path) -> None:
    sup = WorkerSupervisor(_config(tmp_path), _FakeStore(), satellite_status=None)
    ipc_dir = tmp_path / "ipc"
    ipc_dir.mkdir(parents=True)
    old, died, go = await _race_fixture(sup, ipc_dir)

    sweep = asyncio.create_task(sup._sweep_once())
    await died.wait()  # terminate em voo: worker velho morto, cleanup pendente

    # O pedido chega AGORA (dentro do await do terminate do sweep):
    handle2 = await sup.ensure("u1")
    assert handle2 is not old
    assert sup._workers.get("u1") is handle2

    go.set()  # o sweep retoma e roda o cleanup do handle VELHO
    await asyncio.wait_for(sweep, 5)

    # O cleanup do velho NÃO pode apagar o worker novo (identidade):
    assert sup._workers.get("u1") is handle2, (
        "cleanup do handle velho removeu o registro do worker novo"
    )
    assert sup.get_by_token(handle2.token) is handle2, (
        "get_by_token não acha o worker novo (modo 401 do flake)"
    )
    assert (ipc_dir / "u1.pid").read_text(encoding="utf-8").strip() == str(
        handle2.proc.pid
    ), "pid file do worker novo foi apagado pelo cleanup do velho"
    assert (ipc_dir / "u1.sock").exists(), "uds do worker novo foi apagado"


@pytest.mark.timeout(30)
async def test_stale_cleanup_is_a_noop_after_new_spawn(tmp_path: Path) -> None:
    """Cleanup duplicado/de handle velho é no-op — mesmo chamado duas vezes."""
    sup = WorkerSupervisor(_config(tmp_path), _FakeStore(), satellite_status=None)
    ipc_dir = tmp_path / "ipc"
    ipc_dir.mkdir(parents=True)

    old = _handle("u1", 111, ipc_dir, "tok-old")
    sup._workers["u1"] = old
    _write_spawn_files(old, ipc_dir)

    new = _handle("u1", 222, ipc_dir, "tok-new")
    sup._workers["u1"] = new  # spawn mais novo registrado
    _write_spawn_files(new, ipc_dir)

    await sup._cleanup(old)  # cleanup do velho — não pode tocar no novo
    await sup._cleanup(old)  # duplicado — no-op

    assert sup._workers.get("u1") is new
    assert sup.get_by_token("tok-new") is new
    assert (ipc_dir / "u1.pid").read_text(encoding="utf-8").strip() == "222"
    assert (ipc_dir / "u1.sock").exists()


@pytest.mark.timeout(30)
async def test_cleanup_of_current_handle_still_cleans(tmp_path: Path) -> None:
    """O contrato original se mantém: cleanup do handle ATUAL remove registro,
    caminhos e o lock (quando não segurado)."""
    sup = WorkerSupervisor(_config(tmp_path), _FakeStore(), satellite_status=None)
    ipc_dir = tmp_path / "ipc"
    ipc_dir.mkdir(parents=True)

    h = _handle("u1", 111, ipc_dir, "tok")
    sup._workers["u1"] = h
    sup._locks.setdefault("u1", asyncio.Lock())
    _write_spawn_files(h, ipc_dir)

    await sup._cleanup(h)
    await sup._cleanup(h)  # idempotente

    assert "u1" not in sup._workers
    assert not (ipc_dir / "u1.pid").exists()
    assert not (ipc_dir / "u1.sock").exists()


@pytest.mark.timeout(30)
async def test_ensure_waits_for_a_spawning_worker(tmp_path: Path) -> None:
    """Login dispara várias requisições de uma vez: a primeira faz o spawn, as
    outras NÃO podem receber o handle ainda não pronto (socket inexistente →
    503 "worker unreachable" na tela, que depois some sozinho)."""
    sup = WorkerSupervisor(_config(tmp_path), _FakeStore(), satellite_status=None)
    ipc_dir = tmp_path / "ipc"
    ipc_dir.mkdir(parents=True)
    registered = asyncio.Event()
    release = asyncio.Event()
    spawns: list[WorkerHandle] = []

    async def slow_spawn(uid: str) -> WorkerHandle:
        handle = _handle(uid, 333, ipc_dir, "tok")
        sup._workers[uid] = handle  # registrado antes do /health, como o real
        registered.set()
        await release.wait()  # "wait_ready"
        handle.ready = True
        spawns.append(handle)
        return handle

    sup._spawn = slow_spawn  # type: ignore[method-assign]

    first = asyncio.create_task(sup.ensure("u1"))
    await registered.wait()
    second = asyncio.create_task(sup.ensure("u1"))
    await asyncio.sleep(0.05)
    assert not second.done(), "ensure devolveu um worker que ainda não está pronto"

    release.set()
    h1, h2 = await asyncio.wait_for(asyncio.gather(first, second), 5)
    assert h1 is h2 and h2.ready
    assert len(spawns) == 1
