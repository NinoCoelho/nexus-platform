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

## Modos prontos (o agente não monta bytes)
- **DNS:** `dns: {name, type}` (MX padrão; A, AAAA, TXT, NS, CNAME, PTR, SOA, SRV). O servidor monta a pergunta,
  consulta `host`:`port` (padrão `8.8.8.8:53`, que precisa estar na allowlist), refaz por TCP se a resposta
  vier truncada e devolve `result.dns` com `rcode` e os registros decodificados.
- **Ping TCP:** `connect_only: true` só faz o handshake; `duration_ms` é a latência.
- **Ping ICMP:** `ping: {count, timeout_s}` com `host` (IPv4, máx. 10 envios). ICMP não tem porta: vale qualquer
  entrada da allowlist cujo **host** case. Usa socket ICMP sem privilégio; no Linux o GID do gateway precisa estar em
  `net.ipv4.ping_group_range`, senão a chamada devolve `501 icmp_unavailable`.

- **Diálogo (várias trocas na MESMA conexão):** `dialog: {steps: [...]}`, até 20 passos. Cada passo:
  `send`/`send_base64`, `until` ou `until_regex` (fim da resposta), `idle_ms` (sem marcador: encerra ao ficar ocioso),
  `timeout_s`, ou `starttls: true` (upgrade TLS no meio). O passo sem `send` lê o banner. Exemplo SMTP:
  `[{until_regex:"^\\d{3} "}, {send:"EHLO x\r\n", until_regex:"^\\d{3} "}, {send:"MAIL FROM:<a@x>\r\n", ...},
  {send:"RCPT TO:<u@dest>\r\n", ...}, {send:"QUIT\r\n"}]` (o `^\\d{3} ` ignora as linhas `250-` do EHLO).
  Retorna `result.dialog.steps[]` (`sent`, `received`, `timed_out`) e `closed_by_peer`.
  **Anti-spam:** em portas SMTP (25/465/587/2525) comandos `DATA`/`BDAT` são recusados (`403 smtp_data_blocked`);
  o diálogo verifica destinatários, não entrega mensagens. Muitos provedores bloqueiam a saída na porta 25.

## Args da tool
`host`, `port`, `protocol` (tcp|udp), `send` / `send_base64`, `until`, `read_bytes`, `timeout_s`, `tls`.
Retorno: `connected`, `resolved_ip`, `bytes_sent/received`, `data`, `data_base64`, `truncated`, `timed_out`, `duration_ms`.
