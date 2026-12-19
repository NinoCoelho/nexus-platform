# Offboarding and handover

**MUST / MUST NOT / MAY** follow RFC 2119.

When someone leaves, the admin first disables the account, then **offboards** it: login, sessions and
normal worker use stop, but the vault, agent memory and chat history stay where they are. The admin
(master) can then **grant** one or more active users read access to that content; each recipient
browses, searches and **imports copies** into their own vault. When the admin finally **deletes** the
account, the originals are gone and only the copies the recipients already made remain.

Code: `server/src/nexus_platform_server/offboarding.py` (service), `routes_offboarding.py` (HTTP),
`db.py` (tables and triggers), `supervisor.py` (`allow_offboarded`). Web: Admin > Offboarding,
the Offboard action in Admin > Identity, and the Handover screen.

## Account states

```
active ──disable──► disabled ──offboard──► offboarded ──delete──► (gone)
   ▲                   │                        │
   └────── enable ─────┘                        └── handover grants / imports happen here
```

- `active <-> disabled` is the existing toggle (`POST /admin/users/{id}/status`).
- `offboarded` is **one-way**: that same endpoint answers `409 account_offboarded`. The only exits are deletion.
- Only a **disabled**, **non-master** account can be offboarded; only an **offboarded** non-master account can be deleted.
- The master role can be neither offboarded nor deleted (`409 master_role_locked`).

## Who can do what

| actor | allowed |
|---|---|
| master | everything under `/admin/offboarding/*` (offboard, grant, revoke, delete, audit, list). Non-master: `403 master_only`; no token: `401 unauthorized`. |
| active user with an **active grant** on a source | `/api/handover/{source_id}/*` for that source only. |
| anyone else (no grant, revoked grant, source not offboarded, recipient not active, source deleted) | `404 not_found`, uniformly. |

- The 404 is deliberate: the response never reveals whether the account, the grant or the path exists.
- Grants are **per recipient**. A grant to someone else gives nothing.
- A recipient who is disabled or offboarded themselves gets 404 as well (the recipient MUST be `active` at every call).
- `GET /api/handover/grants` lists only the caller's own active grants on still-offboarded sources; the web nav shows Handover only when that list is non-empty.
- The master is not special on `/api/handover/*`: to read a source they need a grant like anyone else.

## What offboarding does

`POST /admin/offboarding/users/{id}/offboard` with a mandatory reason, in this order:

1. Sets the status to `offboarded` (shared status store, same as disable).
2. **Revokes every session** (login tokens). Login answers `403 account_inactive` (only after the password verified). Device tokens and every other `principal_from_bearer` path require `active`, so they are refused too.
3. **Force-restarts the worker** (so nothing keeps running with the old state). It is not respawned for normal use afterwards.
4. **Kicks connected satellite devices** (best effort).
5. **Unpublishes every published dashboard** of the account and notifies viewers (`unpublished`). The slugs stay **reserved** (same as a manual unpublish) and the definitions stay in the vault, so the content is still reachable through handover; only the public/TV exposure stops. A frozen snapshot of a departed person's data MUST NOT keep being served.
6. Writes an `offboard` audit row (reason, e-mail, number of revoked sessions, unpublished slugs).

Things that stay blocked afterwards:

- **Workers:** `supervisor.ensure()` raises `OffboardedUserError` unless called with `allow_offboarded=True`, which only the handover service passes. Hooks from the satellite get `403` instead of waking a worker. The session overview skips offboarded workers. Dashboard keep-alive ignores them.
- **Idle eviction:** a handover worker is evicted after at most 300 s idle (`_OFFBOARDED_IDLE_SECS`), regardless of `worker_idle_secs`.
- **Schedulers:** the worker of an offboarded account is spawned with `NEXUS_PLATFORM_NO_SCHEDULERS=1`; the core then starts no workflow triggers, no dashboard republish and no heartbeat/calendar jobs (`app_lifespan.py`).
- **LLM proxy:** any worker whose account is not `active` gets `403 account_inactive`, so the read-only handover worker cannot spend quota or reach providers.
- **KB and dashboard owner checks** treat `offboarded` as not active.

Offboarding does **not** delete anything: vault, memory and history are intact on disk.

## Handover flow

### 1. Grant (master)

`POST /admin/offboarding/users/{id}/grants` with `recipient_user_id`, mandatory `reason` and `include_history` (default `false`).

- The source MUST be `offboarded` (`409 not_offboarded`); the recipient MUST exist (`404 user_not_found`), be `active` (`409 recipient_inactive`), differ from the source (`409 invalid_recipient`) and not already hold an active grant (`409 grant_exists`).
- Several recipients per source are allowed. After a revoke, a new grant to the same person is allowed.
- A grant stays valid until the master revokes it or the account is deleted. **There is no expiry.**

### 2. Browse, search, filter (recipient)

- **Tree:** the source's vault tree, optionally restricted to a `folder`. Always filtered by the path policy below.
- **Preview:** first 64 KiB of a file (`binary` and `truncated` flags; binary content is not returned).
- **Search:** `q` (full-text through the source worker's `/vault/search`) and/or filters `type` (extensions or aliases `note`, `text`, `image`, `document`, comma-separated), `folder`, `since`/`until` (ISO date or datetime, naive = UTC, compared with the file mtime; files without mtime are dropped when a date filter is set), `limit` (default 50, max 200). Without `q` it is filter-only browsing over the tree. Hits that are not visible (credential-like, hidden, symlink, unknown) are dropped.
- **Sessions:** list of chat sessions, **only** if the grant has `include_history` (`403 history_not_granted` otherwise).

### 3. Dry run

`POST .../import` with `"dry_run": true` expands files and folders, applies the same limits (files and the redacted session markdown are counted together) and returns `dest_dir`, number of files and sessions, total `bytes` and the `skipped` list, **without writing anything**. For sessions, `bytes` is the size of the redacted markdown the real import would write (each session is exported and redacted to compute it).

### 4. Import

Copies go to the recipient's own vault under **`handover/<name>-<date>/`**, where `<name>` is the local part of the source e-mail (lowercased, `[a-z0-9._-]`, max 40 chars) and `<date>` is today's UTC date. The source's relative paths are kept below it; sessions go to `sessions/<id>.md`.

- Writes go through the **recipient's own worker** (`PUT /vault/file` for text, `POST /vault/upload` for binaries), so indexing and history hooks run as for any edit. The gateway never writes into the vault directory itself.
- **No overwrite, ever:** a taken path becomes `a-2.md`, `a-3.md`, … (the recipient's current tree is read first). Importing the same selection twice gives two copies.
- Binary file names are normalised the way `/vault/upload` does (`[^\w.\-]+` becomes `_`) before the dedupe, so the reported path is the written path.
- The operation is **not atomic**: files are copied one by one; a failure is reported in `skipped` with a reason and the rest continues.
- A recipient MAY import as many times as needed while the grant is active and the source exists.

### Limits

| limit | value |
|---|---|
| files per operation (files + expanded folders + sessions) | 300 |
| total bytes per operation (files + session markdown) | 64 MiB |
| text file (known text extension, valid UTF-8) | 1 MiB |
| binary file | 32 MiB |
| sessions per operation | 50 |
| session markdown | 1 MiB (truncated) |
| preview | 64 KiB |
| tree entries considered | 50 000 |

Over the file/byte limit the whole operation is refused (`413 import_too_large`, with counts in `params`). A file over its per-file limit is skipped (`too_large`). Folders count by their expanded contents.

### Exclusions (never listed, previewed or imported)

- **Vault scaffolding** at the vault root: `_system/` and `Calendars/` (created for every account, noise for a recipient; case-insensitive, root only). Same `403 path_not_allowed` / `skipped` treatment.
- **Hidden** path components (any part starting with `.`: `.env*`, `.git`, `.nexus-platform`, markers).
- **Credential-like** files: names `config.toml`, `.env*`, `credentials.json`, `secrets.json`, `auth.json`, the skill catalog's excluded files; stems such as `credential(s)`, `secret(s)`, `token(s)`, `password(s)`, `id_rsa`/`id_ed25519`/`id_ecdsa`/`id_dsa`; suffixes `.sqlite*`, `.db*`, `.pem`, `.key`, `.p12`, `.pfx`, `.kdbx`. (Heuristic by name, not by content.)
- **Symlinks**: any path with a symlink component is hidden (best effort on the gateway side; the worker's own realpath guard also refuses escapes).
- **Invalid paths**: absolute, `..`, `.`, empty parts, backslash, control characters, drive letters, `://` (`400 invalid_path`). A direct request for an excluded path is `403 path_not_allowed`; inside an import it lands in `skipped` (`not_allowed` / `not_found`).

### Sessions

Only with `include_history`. Each session is exported as markdown by the source worker and **redacted**: the literal values of the source user's entitled credentials (6+ chars) are replaced by `[REDACTED]`, then the core's `redact_secrets` patterns run. Session ids MUST match `[A-Za-z0-9._-]{1,128}` (`400 invalid_session_id`).

## What the gateway asks the source worker

Only `GET` on: `/vault/tree`, `/vault/file`, `/vault/raw`, `/vault/search`, `/sessions`, `/sessions/{id}/export`. Anything else raises before a request is built. No write, terminal, bot or tool route is reachable, and the source worker is read through its Unix socket, not from disk.

## Delete

`DELETE /admin/offboarding/users/{id}` (or `POST .../delete`) with `confirm_email`.

- The account MUST be `offboarded` (`409 delete_requires_offboarded`) and `confirm_email` MUST match its e-mail, case-insensitive (`422 confirm_email_mismatch`).
- Order: audit row `user_delete_started` (intent) **first**, then the worker is stopped, the home directory is removed (symlinks removed, not followed; the path MUST be inside `users_dir`, else `500 home_path_invalid`), then the account row and everything keyed by it (sessions, devices, grants as source or recipient, published-dashboard rows, user-scope credentials, KB proposals, skill grants/overrides/clones, etc.). Only then the completion row `user_delete` is written.
- **Originals are gone** and **irreversible**. There is no second copy unless the operator made one outside the product.
- **Recipients' copies stay** in their vaults under `handover/…`.
- **Handover is no longer possible** (grants removed; any call is 404).
- **Audit is kept.** Usage, routing, terminal and socket audit rows are also kept (they only carry the opaque id) for cost history.
- If removing the home fails (`500 home_delete_failed`) the account row is kept (and re-deletable): the log shows `user_delete_started` followed by `user_delete_failed` (same `op_id`, error class only, no secrets), and **no** `user_delete` row. `user_delete` means the home and the DB rows are really gone. Any other failure after the intent row is audited the same way.

## Audit

Table `offboard_audit` (append-only through SQL triggers that abort UPDATE and DELETE): `id`, `ts`, `actor`, `target_user`, `recipient`, `action`, `reason`, `detail_json`, `op_id`. No foreign keys, and e-mails are copied into the detail, so rows survive the deletion of the users they mention.

| action | when | detail |
|---|---|---|
| `offboard` | account offboarded | e-mail, revoked sessions, unpublished slugs |
| `handover_grant` | grant created | grant id, include_history, both e-mails |
| `handover_revoke` | grant revoked (only if it was active) | grant id |
| `handover_browse` | tree, file, search, sessions | summary (kind, folder/path, counts, search terms), not the content |
| `handover_import` | real import (not dry runs) | grant id, destination, bytes, imported (src/dest/bytes) and skipped |
| `user_delete_started` | delete (intent, written before anything is removed) | e-mail, grant ids, home path |
| `user_delete` | delete completed (home and DB rows removed) | e-mail, grant ids, removed home path |
| `user_delete_failed` | delete aborted, account kept | e-mail, error class, error code |

Read it with `GET /admin/offboarding/audit` (master): `limit` (default 100, clamped 1..500), `user_id` (matches `target_user` **or** `recipient`), `action` (one action or a comma-separated list), pagination by `before_id` (id of the last row seen; stable while rows arrive) or `offset`. Newest first. The Admin screen hides `handover_browse` by default (toggle to show) and pages with `before_id`.

**The audit does NOT guarantee:** tamper-proofing (anyone who owns the SQLite file can rewrite or drop the table and its triggers), completeness of what was read (browse rows are summaries; a preview is logged with the byte count, not the content), or that a copy still matches the source later.

## HTTP API

Errors are JSON problems with a stable `code`. Admin routes need a master bearer token.

### Admin (master)

| method, path | body | success | errors |
|---|---|---|---|
| `GET /admin/offboarding` | – | `{accounts: [{id, email, role, created_at, offboarded_at, offboarded_by, reason, grants[]}], limits}` (active and revoked grants) | 401, 403 |
| `POST /admin/offboarding/users/{id}/offboard` | `{reason}` | `{id, status, revoked, unpublished_dashboards[]}` | 404 `user_not_found`; 409 `master_role_locked`, `offboard_requires_disabled`; 422 `reason_required`, `reason_too_long` (2000) |
| `POST /admin/offboarding/users/{id}/grants` | `{recipient_user_id, reason, include_history?}` | grant `{id, source_user_id, recipient_user_id, recipient_email, granted_by, reason, include_history, created_at, revoked_at}` | 404 `user_not_found`; 409 `not_offboarded`, `invalid_recipient`, `recipient_inactive`, `grant_exists`; 422 reason |
| `DELETE /admin/offboarding/grants/{gid}` (also `POST .../revoke`) | – | the grant with `revoked_at` (idempotent) | 404 `grant_not_found` |
| `DELETE /admin/offboarding/users/{id}` (also `POST .../delete`) | `{confirm_email}` | `{id, deleted: true, grants_removed}` | 404 `user_not_found`; 409 `master_role_locked`, `delete_requires_offboarded`; 422 `confirm_email_mismatch`; 500 `home_delete_failed`, `home_path_invalid` |
| `GET /admin/offboarding/audit?limit&user_id&action&before_id&offset` | – | `{items: [row]}` | 401, 403 |

### Recipient (active user with a grant; any failure of the grant check is `404 not_found`)

| method, path | body / query | success | errors |
|---|---|---|---|
| `GET /api/handover/grants` | – | `{grants: [{id, source_user_id, source_email, source_name, include_history, created_at}], limits}` | 401 |
| `GET /api/handover/{src}/tree` | `folder?` | `{entries: [{path, type, size, mtime}]}` | 400 `invalid_path`; 403 `path_not_allowed`; 502/503 `source_unavailable` |
| `GET /api/handover/{src}/file` | `path` | `{path, binary, truncated, content}` (64 KiB prefix) | 400, 403 as above; 404 `not_found` |
| `GET /api/handover/{src}/search` | `q, type, folder, since, until, limit` | `{results: [{path, snippet, size, mtime}], count, q}` | 422 `invalid_date`; 400/403 on `folder`; 502 |
| `GET /api/handover/{src}/sessions` | `limit` (max 500) | `{sessions: [{id, title, created_at, updated_at, archived}]}` | 403 `history_not_granted`; 502 |
| `POST /api/handover/{src}/import` | `{files[], folders[], sessions[], dry_run}` | real: `{dest_dir, imported: [{src, dest, bytes, kind}], skipped: [{path, reason}], count, bytes}`; dry run: `{dry_run, dest_dir, files, sessions, bytes, skipped, limits}` | 400 `invalid_session_id`; 403 `history_not_granted`; 413 `import_too_large`; 503 `recipient_unavailable`, `source_unavailable` |

Skip reasons: `invalid_path`, `not_found`, `not_allowed`, `too_large`, `rejected_<status>`, `recipient_unreachable`.
Request caps: `files` up to 1200 items, `folders` up to 200, `sessions` up to 50.

## Configuration

There is **no dedicated setting**. Relevant existing ones: `users_dir` (delete refuses homes outside it), `worker_idle_secs` (capped to 300 s for offboarded workers), `keep_alive_published_dashboards` (ignored for offboarded owners). Limits are constants in `offboarding.py` and reach the web through the `limits` field. The admin reads them from `GET /admin/offboarding`; recipients from `GET /api/handover/grants`.

## Tests

```
cd server && uv run pytest tests/test_offboarding.py tests/test_offboarding_handover.py -q
cd web && npm run test:handover        # selection, filters, limits, admin model
cd web && npx tsc --noEmit && npm run test:i18n
```

`server/tests/offboarding_fakes.py` holds the fake source/recipient workers. The route-shadowing check (handover routes registered before the `/api` catch-all proxy) is in `test_offboarding.py`.

## What this does NOT do

- **No encryption at rest per user.** Vaults are plain files on the server.
- **Operators with host access can read the files** (and the SQLite databases, including the audit), with or without this feature.
- **No tamper-proofing.** The audit is append-only for the application, not for whoever owns the database file.
- **No automatic retention or expiry.** Offboarded accounts, grants and data stay until the master revokes or deletes them.
- **Backups made outside the product are not affected** by delete: copies in snapshots or backup tools survive.
- **Redaction covers known secrets, not personal data.** Chat history may contain personal data; that is why it needs the explicit `include_history` flag. Review before granting.
- **Credential exclusion is by file name and path**, not by content scanning: a secret inside an ordinary note is copied like any other text.
- **Not an HR or legal compliance feature by itself.** It does not decide what MAY be handed over, for how long, or under which legal basis; that is the organisation's process.
- **No cross-user agent read tool.** The agent never reads another user's vault; the recipient imports copies and the agent works on those in the recipient's own vault.
- No restore: an account cannot leave `offboarded`, and a deleted one cannot be recovered by the product.
