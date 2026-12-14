"""Reaper de processos órfãos — pid files sem dono vivo.

Workers órfãos são o pior estado do sistema: consomem CPU/RAM do host e
servem token que o gateway já esqueceu (invariante nº 9 em espírito — nada
acumula entre reinícios). Dois gatilhos, uma regra: pid file sem handle
registrado morre.

* boot do gateway (:func:`reap_orphans`) — tudo que sobrou do restart;
* sweep periódico (:func:`reap_stray_pid_files`) — spawns que morreram no
  meio, cujo pid file ficou para trás.
"""

from __future__ import annotations

import contextlib
import logging
import os
import signal
from pathlib import Path

log = logging.getLogger(__name__)


def reap_orphans(ipc_dir: Path) -> None:
    """Gateway reiniciou ⇒ workers antigos ficaram órfãos (tokens perdidos)."""
    if not ipc_dir.exists():
        return
    for pid_file in ipc_dir.glob("*.pid"):
        with contextlib.suppress(Exception):
            pid = int(pid_file.read_text(encoding="utf-8").strip())
            os.kill(pid, signal.SIGTERM)
        pid_file.unlink(missing_ok=True)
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
    for pid_file in ipc_dir.glob("*.pid"):
        uid = pid_file.stem
        if uid in in_flight:
            continue  # spawn em voo — não matar
        with contextlib.suppress(Exception):
            pid = int(pid_file.read_text(encoding="utf-8").strip())
            if pid not in live_pids:
                os.kill(pid, signal.SIGTERM)
                pid_file.unlink(missing_ok=True)
