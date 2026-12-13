# worker — wrapper fino por usuário

Subprocesso spawnado pelo supervisor do gateway: importa o loop do nexus com `HOME=<home do usuário>` e registry conforme [`../docs/tools-classification.md`](../docs/tools-classification.md) — **sem** tools locais (ausência física) e **com** proxy stubs do bridge para as tools habilitadas.

## Contrato de spawn (normativo — `../docs/architecture.md`)

- env obrigatório: `NEXUS_USER_ID`, `NEXUS_USER_HOME`
- UID Unix **distinto** do gateway; token efêmero de instância escopado ao `user_id`
- IPC por UDS `/run/nexus-platform/workers/<uid>.sock` (`0660` grupo `nexus-ipc`, diretório `0750`) — nunca porta TCP
- evicção idle ~30 min com **graceful drain**; single-flight lock por `user_id`

## Hoje (skeleton)

Stub que valida o ambiente — o loop real entra na fase 1:

```bash
uv run python -m nexus_platform_worker
```
