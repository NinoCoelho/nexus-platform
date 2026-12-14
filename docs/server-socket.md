# Tool `socket` no servidor — consultas TCP/UDP por grupo

Permite que um skill abra **uma conexão TCP/UDP a partir do servidor** (ex.: consultas MX),
com permissão por **grupo** e allowlist de destinos. O socket é aberto **no gateway,
nunca no worker** (mesma invariante do terminal: o worker compartilha o UID do gateway).

```
worker (stub proxy `socket`) ──POST /internal/bridge/dispatch──▶ gateway
   grupo sem can_server_socket ──▶ 403 socket_not_enabled
   destino fora da allowlist   ──▶ 403 destination_not_allowed
   IP resolvido não público    ──▶ 403 destination_blocked
   ok ──▶ conecta no IP validado, envia, lê, fecha, audita
```

## Liberar um grupo
Admin → Grupos → (grupo) → **Socket**: ligar, listar destinos, salvar. Flags do plano:

| Flag | Default | Significado |
|---|---|---|
| `can_server_socket` | falso | libera a tool para o grupo |
| `socket_allow` | `[]` | `host:porta`, `host:*`, `*.dominio:porta`, `1.2.3.4:porta` (vazia = nega tudo) |
| `socket_timeout_s` | 15 (máx 120) | teto por chamada |
| `socket_max_bytes` | 65536 (máx 1 MiB) | teto de leitura/escrita |
| `socket_max_concurrent` | 4 | sockets simultâneos por usuário |

A visibilidade da tool no agente é decidida no spawn do worker (`NEXUS_PLATFORM_SOCKET=1`);
**a autorização real é do gateway a cada chamada** (mudança de flag vale na hora para
negar; para a tool aparecer, o worker precisa renascer).

## Segurança (fixa no código)
- Host resolvido no gateway; conexão vai ao **IP já validado** (sem rebinding).
- Loopback, RFC1918, link-local e metadata só passam se o **IP literal** estiver na allowlist.
- Sem confirmação por chamada: o admin já aprovou o destino. Auditoria em `socket_audit`
  (`GET /admin/socket/audit`): usuário, destino, IP, bytes, status, duração.
- Request/response único, sem sessão persistente. `tls: true` faz TLS direto (sem STARTTLS).

## Args da tool
`host`, `port`, `protocol` (tcp|udp), `send` / `send_base64`, `until`, `read_bytes`, `timeout_s`, `tls`.
Retorno: `connected`, `resolved_ip`, `bytes_sent/received`, `data`, `data_base64`, `truncated`, `timed_out`, `duration_ms`.
