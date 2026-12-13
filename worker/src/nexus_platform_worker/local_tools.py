"""Ferramentas cujo recurso vive na máquina do usuário — AUSÊNCIA FÍSICA no
worker do servidor (invariante nº 1 / docs/tools-classification.md).

O worker patchea `build_tool_registry` ANTES de importar o nexus para
desregistrar cada uma destas tools. Segurança por ausência física — não por
permissão em runtime. `ask_user` fica (HITL de servidor via gateway).
"""

LOCAL_TOOLS = frozenset(
    {
        "terminal",
        "browser",
        "page",
        "site_credentials",
        "agent_delegate",
        "delegate_status",
        "acp_call",
    }
)
