# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Env do spawn do worker — tudo que o processo do usuário enxerga ao nascer.

Um lugar só para o contrato de env (o supervisor só o consome): base do nexus
headless, seam de plataforma (bridge/skills), §14.1 capabilities (+ estado
vivo) e §7.1 credenciais de serviço. Valores de credencial existem apenas
neste dict em memória e no processo do worker — nunca em API de cliente,
prompt ou transcrição (invariante nº 15); revogação vale no próximo spawn.
"""

from __future__ import annotations

import json
import logging
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

from platform_core.secrets import platform_env_name

from .capabilities import (
    bridge_tools_for_plan,
    capability_env,
    capability_state_path,
    write_capability_state,
)
from .seed_skills import bundled_skills_dir, platform_skills_dir

log = logging.getLogger(__name__)


def build_worker_env(
    config: Any,
    store: Any,
    user_id: str,
    user: dict[str, Any],
    *,
    uds_path: str,
    token: str,
    satellite_status: Callable[[str], bool] | None,
) -> dict[str, str]:
    """The complete env for a `nexus_platform_worker` process."""
    env = os.environ.copy()
    _apply_base(env, config, user_id, user, uds_path=uds_path, token=token)
    _apply_seams(env, config)
    # Fase 5: tools somente-leitura kb_search/kb_read (consultam o gateway, que
    # aplica grants/ACL por usuário — o worker nunca toca arquivos da KB).
    from .enterprise_store import kb_tools_wanted

    if kb_tools_wanted(config, store):
        env["NEXUS_PLATFORM_KB"] = "1"
    else:
        env.pop("NEXUS_PLATFORM_KB", None)
    _apply_capabilities(env, config, store, user_id, user, satellite_status)
    _apply_credentials(env, config, store, user_id)
    _apply_model_caps(env, config, store, user)
    return env


def _apply_base(
    env: dict[str, str],
    config: Any,
    user_id: str,
    user: dict[str, Any],
    *,
    uds_path: str,
    token: str,
) -> None:
    env.update(
        {
            "HOME": str(user["home_path"]),
            "NEXUS_USER_ID": user_id,
            "NEXUS_USER_HOME": str(user["home_path"]),
            "NEXUS_INSTANCE_TOKEN": token,
            "NEXUS_GATEWAY_IPC": uds_path,
            "NEXUS_LLM_BASE_URL": f"{config.gateway_base_url}/internal/llm/v1",
            "NEXUS_LLM_API_KEY": token,
            # O worker NUNCA fixa o model: envia "auto" e o gateway resolve
            # (DB de modelos → router heurístico → default). Fixar aqui o
            # default do toml burlava o roteador — toda chamada do worker
            # nascia com model explícito e era cobrada sem roteamento.
            "NEXUS_LLM_MODEL": "auto",
            "NEXUS_DISABLE_VAULT_WATCH": "1",
            "NEXUS_DISABLE_OCR": "1",
            "NEXUS_SKILLS_SKIP_VENV": "1",
            "NEXUS_HEADLESS_BOOT": "1",
            # Modelos (HF/fastembed/spaCy) são recursos de HOST — cache
            # compartilhado, não re-download por usuário (invariante nº 2
            # em espírito: infra no control plane, não no home do usuário)
            "HF_HOME": str(config.cache_dir / "huggingface"),
            "XDG_CACHE_HOME": str(config.cache_dir / "xdg"),
            "NEXUS_PLATFORM_IPC_DIR": str(config.ipc_dir),
            "NEXUS_PLATFORM_GATEWAY_URL": config.gateway_base_url,
            # Seam de plataforma: usuário = master do próprio worker
            # (libera bot_config/teams/session_dispatch — coordinator_tools)
            "NEXUS_PLATFORM_MASTER": "1",
        }
    )


def _apply_seams(env: dict[str, str], config: Any) -> None:
    if config.seed_skills:
        # Semeia só as builtin listadas — deployment enxuto (revisão do
        # owner); unset semeia todas (padrão do nexus local).
        env["NEXUS_SKILLS_SEED_ONLY"] = config.seed_skills
    if config.bridge_tools:
        # Tools locais que o worker expõe como PROXY STUBS (dispatch pelo
        # bridge até o satélite). Vazio = desligado (invariante nº 1).
        env["NEXUS_PLATFORM_BRIDGE_TOOLS"] = ",".join(config.bridge_tools)
    # Catálogo de skills com um dono só: o diretório que o platform_core lê
    # (SKILLS_DIR, sob o HOME do usuário) e a fonte bundled resolvida PELO
    # GATEWAY — BUG A (2026-12-13) mostrou o worker nascendo com 0 skills
    # quando o default do core não achava o bundle. Explicito > implícito.
    # Regra inviolável: diretório de estado é sempre .nexus-platform — o
    # caminho legado está proibido (teste-guarda core/test_home_dir_rule).
    user_home = env.get("NEXUS_USER_HOME", "")
    if user_home:
        env["NEXUS_SKILLS_DIR"] = str(platform_skills_dir(user_home))
    bundled = bundled_skills_dir()
    if bundled is not None:
        env["NEXUS_BUILTIN_SKILLS_DIR"] = str(bundled)


def capability_snapshot(
    config: Any,
    store: Any,
    user_id: str,
    user: dict[str, Any],
    satellite_status: Callable[[str], bool] | None,
) -> tuple[dict[str, str], list[str]]:
    """§14.1 + overrides: o env de capabilities e as skills desligadas do usuário.

    Uma função só para os dois consumidores (spawn e refresh ao vivo) —
    nunca divergem sobre o que o worker deve ver.
    """
    plan = store.get_plan(str(user.get("plan_id") or ""))
    connected = bool(satellite_status and satellite_status(user_id))
    env = capability_env(plan, satellite_connected=connected, bridge_enabled=bool(config.bridge_tools))
    disabled = sorted(store.disabled_skills(user_id))
    if disabled:
        env["NEXUS_SKILLS_DISABLE"] = ",".join(disabled)
    else:
        env.pop("NEXUS_SKILLS_DISABLE", None)
    return env, disabled


def host_state(store: Any, user: dict[str, Any]) -> dict[str, Any]:
    """Seções `features` + `global` do estado vivo (política do host)."""
    from .capabilities import feature_snapshot

    plan = store.get_plan(str(user.get("plan_id") or ""))
    out: dict[str, Any] = {"features": feature_snapshot(plan)}
    from .capabilities import GLOBAL_KEYS

    globals_: dict[str, Any] = {}
    for key in GLOBAL_KEYS:
        value = store.get_global_setting(key)
        if value:
            globals_[key] = value
    if globals_:
        out["global"] = globals_
    return out


def _apply_capabilities(
    env: dict[str, str],
    config: Any,
    store: Any,
    user_id: str,
    user: dict[str, Any],
    satellite_status: Callable[[str], bool] | None,
) -> None:
    """§14.1 — capability tags: o catálogo do worker marca `requires:
    satellite` como indisponível quando o plano não permite, o bridge está
    desligado ou nenhum satélite do usuário está conectado (o agente responde
    com graça em vez de tomar "tool not found")."""
    cap_env, disabled = capability_snapshot(config, store, user_id, user, satellite_status)
    env.update(cap_env)
    # Tool `socket`: o worker só registra o stub se o grupo a libera (visibilidade;
    # a autorização real é do gateway a cada chamada — docs/server-socket.md).
    from .socket_policy import socket_policy

    if socket_policy(store.get_plan(str(user.get("plan_id") or ""))) is not None:
        env["NEXUS_PLATFORM_SOCKET"] = "1"
    # `terminal_job`: o stub só existe se o grupo libera jobs (a autorização real
    # é do gateway a cada chamada — docs/server-terminal.md).
    from .terminal_sandbox import terminal_policy

    job_policy = terminal_policy(store.get_plan(str(user.get("plan_id") or "")))
    sandbox_jobs = bool(job_policy is not None and job_policy.max_jobs > 0 and config.terminal_enabled)
    if sandbox_jobs:
        env["NEXUS_PLATFORM_TERMINAL_JOBS"] = "1"
    else:
        env.pop("NEXUS_PLATFORM_TERMINAL_JOBS", None)
    # Stubs do satélite (`filesystem`, `terminal_job`) só para quem o plano permite.
    if config.bridge_tools:
        allowed = bridge_tools_for_plan(
            config.bridge_tools,
            store.get_plan(str(user.get("plan_id") or "")),
            sandbox_jobs=sandbox_jobs,
        )
        if allowed:
            env["NEXUS_PLATFORM_BRIDGE_TOOLS"] = ",".join(allowed)
        else:
            env["NEXUS_PLATFORM_BRIDGE_TOOLS"] = ""
    state_path = capability_state_path(user["home_path"])
    try:
        write_capability_state(
            state_path, env, disabled_skills=disabled, extra=host_state(store, user)
        )
    except Exception:  # estado vivo é otimização — o env do spawn basta
        log.exception("capabilities: falha ao gravar o estado vivo (user %s)", user_id)
    env["NEXUS_PLATFORM_CAPABILITY_STATE"] = str(state_path)


def entitled_credential_values(config: Any, store: Any, user_id: str) -> dict[str, str]:
    """§7.1 — SET ENTITULADO do usuário (privadas ∪ org concedidas a ele/plano ∪
    org concedidas a skills) já decifrado, indexado pelo nome do env
    (``NEXUS_PLATFORM_CRED_<NOME>``). Fonte única do spawn e do push ao vivo."""
    user_row = store.get_user(user_id)
    if user_row is None:
        return {}
    # mesmo segredo do auth (jwt_secret no data_dir) — a chave Fernet de
    # credenciais deriva dele, igual no gateway.
    from .security import fernet_for

    secret = (Path(config.data_dir) / "jwt_secret").read_text(encoding="utf-8").strip()
    f = fernet_for(secret)
    out: dict[str, str] = {}
    for cred in store.resolve_credentials_for_user(user_row):
        # nome → env var é contrato único no core (`env_key`), o mesmo que
        # o `$NAME` das skills resolve no worker. Ordem do store: a PRÓPRIA do
        # usuário vem por último e vence a corporativa de mesmo nome.
        env_name = platform_env_name(str(cred["name"]))
        out[env_name] = f.decrypt(cred["value_enc"].encode("utf-8")).decode("utf-8")
    return out


def _apply_credentials(env: dict[str, str], config: Any, store: Any, user_id: str) -> None:
    """Injeta no env do spawn, memory-only, por NOME."""
    try:
        env.update(entitled_credential_values(config, store, user_id))
    except Exception:
        log.exception("credenciais: falha na injeção do spawn (user %s)", user_id)


def effective_context_window(entry: Any) -> int:
    """Janela que o worker deve usar para um modelo do gateway: a cadastrada
    no Admin ou, vazia, a conhecida pelo core para o modelo upstream (ex.:
    glm-5.x → 200K). Sem isso o worker caía no fallback de 32K, porque pede
    "auto"/"strategy:*", nomes que a tabela do core não reconhece. 0 = desconhecida."""
    if getattr(entry, "context_window", 0) > 0:
        return int(entry.context_window)
    from platform_core.agent.loop.overflow import known_context_window

    return known_context_window(str(getattr(entry, "upstream_model", "") or ""))


def _apply_model_caps(env: dict[str, str], config: Any, store: Any, user: dict[str, Any]) -> None:
    """Capacidades dos modelos que o grupo do usuário pode usar, calculadas no
    spawn: NEXUS_LLM_CONTEXT_WINDOW = MENOR janela conhecida (o roteador pode
    cair em qualquer um; NULL ignorado — sem nenhuma conhecida não define, o
    core assume 32K) e NEXUS_LLM_TAGS=vision se algum modelo tem visão."""
    from types import SimpleNamespace

    from .llm_proxy import _entry_from_row, model_allowed

    # Herdado do ambiente do gateway não pode vazar para o worker.
    env.pop("NEXUS_LLM_CONTEXT_WINDOW", None)
    env.pop("NEXUS_LLM_TAGS", None)
    env.pop("NEXUS_LLM_VISION_MODELS", None)
    try:
        plan = store.get_plan(str(user.get("plan_id") or ""))
        ns = SimpleNamespace(store=store, config=config)
        windows: list[int] = []
        vision = False
        vision_names: list[str] = []
        for row in store.list_models(enabled_only=True):
            entry = _entry_from_row(ns, row)
            if entry is None or not model_allowed(plan, entry.name):
                continue
            window = effective_context_window(entry)
            if window > 0:
                windows.append(window)
            vision = vision or entry.vision
            if entry.vision:
                vision_names.append(entry.name)
        if windows:
            env["NEXUS_LLM_CONTEXT_WINDOW"] = str(min(windows))
        if vision:
            env["NEXUS_LLM_TAGS"] = "vision"
        # Quais modelos (por nome no gateway) veem imagens: o controle do desktop só roda neles.
        env["NEXUS_LLM_VISION_MODELS"] = json.dumps(vision_names)
    except Exception:
        log.exception("capacidades de modelo: falha no spawn")
