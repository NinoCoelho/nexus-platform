# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Reaper de processos órfãos — pid files sem dono vivo.

Workers órfãos são o pior estado do sistema: consomem CPU/RAM do host e
servem token que o gateway já esqueceu (invariante nº 9 em espírito — nada
acumula entre reinícios). Dois gatilhos, uma regra: pid file sem handle
registrado morre.

* boot do gateway (:func:`reap_orphans`) — tudo que sobrou do restart;
* sweep periódico (:func:`reap_stray_pid_files`) — spawns que morreram no
  meio, cujo pid file ficou para trás.

**Adotar não é opção, é intencional** (decisão de design): o estado de um
worker é efêmero — o token da instância morreu com o gateway antigo, as
sessões vivem no SQLite do usuário e o gateway re-spawna on demand. Um
worker órfão "adotado" seria um processo servindo token que ninguém consegue
revogar.

Defeito observado ao vivo (2026-12-13): após ``launchctl kickstart -k`` do
gateway, um worker ficou vivo com PPID 1. O SIGTERM sozinho não bastou — o
uvicorn do worker encerra graciosamente e ESPERA conexões abertas (SSE preso
sem timeout segura o shutdown para sempre). Agora o reaper escala
SIGTERM → SIGKILL após uma carência curta (o mesmo contrato do
``_terminate`` do supervisor), e o worker limita o shutdown gracioso a 10s
(``timeout_graceful_shutdown``) — as duas metades do mesmo conserto.
"""

from __future__ import annotations

import contextlib
import logging
import os
import signal
import time
from pathlib import Path

log = logging.getLogger(__name__)

# SIGTERM → carência → SIGKILL. Orfão não tem valor em drain elegante: melhor
# 3s de graça do que um processo preso para sempre.
_GRACE_SECS = 3.0


def reap_orphans(ipc_dir: Path) -> None:
    """Gateway reiniciou ⇒ workers antigos ficaram órfãos (tokens perdidos)."""
    if not ipc_dir.exists():
        return
    pairs: list[tuple[Path, int]] = []
    for pid_file in ipc_dir.glob("*.pid"):
        with contextlib.suppress(Exception):
            pairs.append((pid_file, int(pid_file.read_text(encoding="utf-8").strip())))
    _terminate_stale(pairs)
    for sock in ipc_dir.glob("*.sock"):
        sock.unlink(missing_ok=True)


def reap_stray_pid_files(
    ipc_dir: Path,
    *,
    live_pids: set[int],
    in_flight: set[str],
) -> None:
    """Mata workers cujo pid file não corresponde a handle nem a spawn em voo.

    ``in_flight`` carrega os user_ids com spawn em andamento — matar esse
    processo seria matar o filho que o supervisor acabou de nascer esperando.
    """
    if not ipc_dir.exists():
        return
    pairs: list[tuple[Path, int]] = []
    for pid_file in ipc_dir.glob("*.pid"):
        uid = pid_file.stem
        if uid in in_flight:
            continue  # spawn em voo — não matar
        with contextlib.suppress(Exception):
            pid = int(pid_file.read_text(encoding="utf-8").strip())
            if pid not in live_pids:
                pairs.append((pid_file, pid))
    _terminate_stale(pairs)


def _terminate_stale(pairs: list[tuple[Path, int]]) -> None:
    """SIGTERM em todos, carência única, SIGKILL nos sobreviventes."""
    if not pairs:
        return
    for _path, pid in pairs:
        with contextlib.suppress(ProcessLookupError, OSError):
            os.kill(pid, signal.SIGTERM)
    deadline = time.monotonic() + _GRACE_SECS
    while time.monotonic() < deadline and any(_alive(pid) for _path, pid in pairs):
        time.sleep(0.1)
    for pid_file, pid in pairs:
        if _alive(pid):
            log.warning("orphans: pid %d ignorou SIGTERM — SIGKILL", pid)
            with contextlib.suppress(ProcessLookupError, OSError):
                os.kill(pid, signal.SIGKILL)
        pid_file.unlink(missing_ok=True)


def _alive(pid: int) -> bool:
    with contextlib.suppress(ProcessLookupError):
        os.kill(pid, 0)
        return True
    return False  # EPERM significa vivo, mas pid files só saem do próprio host
