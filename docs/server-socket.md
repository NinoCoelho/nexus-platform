# `socket` tool on the server — TCP/UDP queries per group

Lets a skill open **a TCP/UDP connection from the server** (e.g. MX lookups),
with permission per **group** and a destination allowlist. The socket is opened **in the gateway,
never in the worker** (same invariant as the terminal: the worker shares the gateway's UID).

```
worker (proxy stub `socket`) ──POST /internal/bridge/dispatch──▶ gateway
   group without can_server_socket ──▶ 403 socket_not_enabled
   destination outside the allowlist ──▶ 403 destination_not_allowed
   resolved IP not public            ──▶ 403 destination_blocked
   ok ──▶ connects to the validated IP, sends, reads, closes, audits
```

## Enabling a group
Admin → Groups → (group) → **Socket**: turn on, list destinations, save. Plan flags:

| Flag | Default | Meaning |
|---|---|---|
| `can_server_socket` | false | enables the tool for the group |
| `socket_allow` | `[]` | `host:port`, `host:*`, `*.domain:port`, `1.2.3.4:port` (empty = deny all) |
| `socket_timeout_s` | 15 (max 120) | per-call cap |
| `socket_max_bytes` | 65536 (max 1 MiB) | read/write cap |
| `socket_max_concurrent` | 4 | simultaneous sockets per user |

The tool's visibility to the agent is decided at worker spawn (`NEXUS_PLATFORM_SOCKET=1`);
**the real authorization belongs to the gateway on every call** (a flag change takes effect
immediately for denying; for the tool to appear, the worker must be respawned).

## Security (fixed in code)
- Host resolved in the gateway; the connection goes to the **already-validated IP** (no rebinding).
- Loopback, RFC1918, link-local and metadata pass only if the **literal IP** is in the allowlist.
- No per-call confirmation: the admin already approved the destination. Audit in `socket_audit`
  (`GET /admin/socket/audit`): user, destination, IP, bytes, status, duration.
- Single request/response, no persistent session. `tls: true` does direct TLS (no STARTTLS).

## Ready-made modes (the agent doesn't build bytes)
- **DNS:** `dns: {name, type}` (MX by default; A, AAAA, TXT, NS, CNAME, PTR, SOA, SRV). The server builds the question,
  queries `host`:`port` (default `8.8.8.8:53`, which must be in the allowlist), retries over TCP if the response
  comes back truncated and returns `result.dns` with `rcode` and the decoded records.
- **TCP ping:** `connect_only: true` only does the handshake; `duration_ms` is the latency.
- **ICMP ping:** `ping: {count, timeout_s}` with `host` (IPv4, max 10 sends). ICMP has no port: any
  allowlist entry whose **host** matches is valid. Uses an unprivileged ICMP socket; on Linux the gateway's GID must be in
  `net.ipv4.ping_group_range`, otherwise the call returns `501 icmp_unavailable`.

- **Dialog (several exchanges on the SAME connection):** `dialog: {steps: [...]}`, up to 20 steps. Each step:
  `send`/`send_base64`, `until` or `until_regex` (end of response), `idle_ms` (no marker: ends when idle),
  `timeout_s`, or `starttls: true` (TLS upgrade mid-stream). A step without `send` reads the banner. SMTP example:
  `[{until_regex:"^\\d{3} "}, {send:"EHLO x\r\n", until_regex:"^\\d{3} "}, {send:"MAIL FROM:<a@x>\r\n", ...},
  {send:"RCPT TO:<u@dest>\r\n", ...}, {send:"QUIT\r\n"}]` (the `^\\d{3} ` skips the `250-` lines of EHLO).
  Returns `result.dialog.steps[]` (`sent`, `received`, `timed_out`) and `closed_by_peer`.
  **Anti-spam:** on SMTP ports (25/465/587/2525) `DATA`/`BDAT` commands are refused (`403 smtp_data_blocked`);
  the dialog verifies recipients, it does not deliver messages. Many providers block outbound on port 25.

## Tool args
`host`, `port`, `protocol` (tcp|udp), `send` / `send_base64`, `until`, `read_bytes`, `timeout_s`, `tls`.
Return: `connected`, `resolved_ip`, `bytes_sent/received`, `data`, `data_base64`, `truncated`, `timed_out`, `duration_ms`.
