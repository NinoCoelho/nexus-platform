# Corporate identity, Knowledge Base, and SharePoint (Phase 5)

Scope: OIDC login with Entra ID (supplements password login), a global Knowledge Base (KB)
at `/kb`, and SharePoint as RAG with **permission trimming**. Master plan
§9; invariants §10 (nos. 2, 9, 10, 15, 16) apply in full.

> **Verification status.** Everything was tested with **fake** IdP and Graph
> (`httpx.MockTransport`, see `server/tests/enterprise_fakes.py`). No real Entra
> tenant was used: live behavior (real claim formats,
> SharePoint `/permissions`, throttling limits, consent) has **not been
> verified**. Run the checklist in section 8 on the first real tenant.

## 1. Component map

| Component | Where |
|---|---|
| Config (`[auth.oidc]`, `[sharepoint]`, `[kb]`) | `server/.../enterprise_config.py` (+ `enterprise` field in `config.py`) |
| Tables (same `platform.db`) | `enterprise_store.py` (settings, Entra identity, group map, OIDC state/handoff, KB grants, sync status, drives) |
| OIDC (code + PKCE, JWKS, JIT, groups) | `oidc.py`, `routes_oidc.py` |
| Graph app-only (token, pagination, download) | `graph.py` |
| Single FTS5 index + ACL + authorization at query time | `knowledge.py` (`knowledge.db`, separate from `platform.db` and the vaults) |
| File-based KB (`<data_dir>/kb/<space>/…`) | `knowledge.py::KnowledgeBase`, `routes_kb.py` |
| PDF/docx/xlsx/pptx → markdown extractors | `kb_extractors.py` (stdlib + `pypdf`, no new dependency) |
| SharePoint connector + incremental sync | `sharepoint.py` |
| Aggregate, scheduler, and directory job | `enterprise.py` (`app.state.platform.enterprise`) |
| Admin (config, group map, roles, status) | `routes_identity.py`; web: Admin → "Enterprise" |
| Agent tools `kb_search` / `kb_read` / `kb_propose` | `worker/.../kb_tools.py` → `POST /internal/kb/{search,read,propose}`. `kb_propose` does not publish: it creates a pending proposal (table `kb_proposals`, max. 20 per user) that master/kb-editor reviews at `/kb/proposals` (UI: Knowledge → Suggestions) |
| "Knowledge" UI and `kb://` citations | `web/src/screens/Knowledge.tsx`, `components/kb/KbLink.tsx` |

The whole state folder is `<NEXUS_PLATFORM_HOME>` (`.nexus-platform`); nothing uses `.nexus`.

## 2. Registering the app in Entra ID

Recommended: **two app registrations** (least privilege) — one for login/directory and
another for SharePoint. A single one also works (just use the same client ID/secret in both sections).

### 2.1 Login app (OIDC + directory)

> **Wizard.** In Admin → Identity (Entra ID) there is a step-by-step guide with checkpoints
> (`POST /admin/identity/oidc/check`): `config` (tenant/client/secret), `tenant` (OIDC metadata),
> `secret` (app-only token; hints for AADSTS7000215 invalid secret — you copied the *Secret ID*, 7000222
> expired, 700016 client not found), `graph` (consent for `User.Read.All`/`GroupMember.Read.All`;
> *warn* only) and `redirect` (http outside localhost = failure). "Enable" only works with no failures.
> The displayed Redirect URI comes from the host the admin used (`Origin`) and is saved in step 1.

1. Entra admin center → *App registrations* → *New registration*. Name: `Nexus Platform`.
   *Supported account types*: **Single tenant** (never multi-tenant: `iss`/`tid` is pinned to the tenant).
2. *Redirect URI* (**Web** platform): `https://<gateway-host>/auth/oidc/callback`
   (exactly the value of the "Redirect URI" field in Admin; behind a reverse proxy, fill it in
   explicitly — the gateway only infers it from the request host). For local testing:
   `http://127.0.0.1:18900/auth/oidc/callback`.
3. *Certificates & secrets* → *New client secret*. Save the value (it only appears once).
4. *Token configuration* → *Add groups claim* → **Security groups** → in the ID token, emit
   **Group ID**. (More than 200 groups causes "overage": the gateway resolves it via Graph, see below.)
   Optional: *optional claims* `email`, `upn` in the ID token.
   Required to confirm identity when connecting devices: optional ID-token claim `auth_time`.
5. *API permissions* (Microsoft Graph):
   - **Delegated**: `openid`, `profile`, `email` (login).
   - **Application** (only if you use the directory job and/or group overage):
     `User.Read.All` and `GroupMember.Read.All`.
   - Click **Grant admin consent** — without admin consent, application permissions do not take effect.

### 2.2 SharePoint app

1. New registration, single tenant, no redirect URI (app-only flow).
2. Client secret as above.
3. *API permissions* → Microsoft Graph → **Application**:
   `Sites.Read.All` and `Files.Read.All` (reading libraries, delta, content, and `/permissions`).
   *Grant admin consent*.
   - Narrower-scope alternative: `Sites.Selected` + a per-site grant
     (`POST /sites/{id}/permissions` with role `read`). Validate in a test environment that
     listing `/permissions` per item is still authorized in this mode — not verified.
4. No write permission is requested: the connector is read-only.

**Setup wizard** (Admin > SharePoint): app (reuse the Microsoft login app or a dedicated one) >
permissions > test (`POST /admin/sharepoint/check`: config, secret, consent, selected sites) > pick.
- `GET /admin/sharepoint/sites?q=` lists team/communication sites (`/sites/getAllSites`, or
  `/sites?search=` with `q`; OneDrive sites left out, 500 max). `GET /admin/sharepoint/libraries?site=`
  lists a site's document libraries. All master only.
- `Sites.Selected` cannot list sites: add each one by hand.
- With the shared app, the backend refuses a new secret on save (`sharepoint_shared_secret`).
- The crawl never runs CPU work on the gateway's event loop: extraction in a child process
  (120 s per file, 1 GB on Linux, 2,000,000 chars, 256 table columns), index writes in threads,
  delta cursor saved per page. Scheduled runs wait 5 min after boot. Log:
  `<home>/logs/sharepoint-sync.log`. Stop it with `enabled = false` or `sync_minutes = 0`.
- The choice is saved as `sites` plus `site_libraries` (`{site: [drive_id]}`; no entry = all
  libraries, still filtered by the legacy `libraries` names). The wizard clears `libraries`.
- **Deselecting removes content**: documents of a library that left the selection are deleted from
  the index on save and again at the end of each sync (never because a Graph listing failed).

### 2.3 Where each value goes

In Admin → **Enterprise → Identity (Entra ID)** and **SharePoint**: tenant (GUID or domain),
client ID, and the **client secret** (write-only field: saving replaces it; the value is stored as an encrypted
**org** credential — `entra-client-secret` / `sharepoint-client-secret` — and is never returned
by the API). Alternatively, leave everything in `platform.toml` and register only the secret in the UI.

## 3. `platform.toml`

```toml
[auth.oidc]
enabled = true
tenant = "00000000-0000-0000-0000-000000000000"   # GUID (or domain); never "common"
client_id = "11111111-1111-1111-1111-111111111111"
client_secret_credential = "entra-client-secret"  # NAME of the org credential (write-only)
redirect_uri = "https://nexus.company.com/auth/oidc/callback"
allowed_domains = ["company.com"]                 # empty = nobody gets in (fail closed)
auto_provision = true                             # JIT: creates the account on first login
link_existing = true                              # links a local account with the same email
link_master = false                               # master accounts are NOT linked by email
label = "Sign in with Microsoft"
sync_minutes = 60                                 # directory job; 0 = manual only
# authority = "https://login.microsoftonline.com/<tenant>/v2.0"   # override (sovereign clouds)

[sharepoint]
enabled = true
tenant = "00000000-0000-0000-0000-000000000000"
client_id = "22222222-2222-2222-2222-222222222222"
client_secret_credential = "sharepoint-client-secret"
sites = ["company.sharepoint.com:/sites/hr", "company.sharepoint.com:/sites/legal"]
libraries = ["Documents", "Policies"]             # empty = all document libraries of the site
sync_minutes = 60                                 # incremental delta; 0 = manual only
acl_refresh_minutes = 60                          # ACL re-read (delta does not signal permission changes)
acl_max_age_hours = 48                            # ACL older than this = document invisible (0 = off)
max_file_mb = 25

[kb]
enabled = true
max_doc_kb = 512
```

Admin can override the **non-secret** fields (table `enterprise_settings`); the effective
config is toml + overrides. Changes take effect without a restart.

## 4. Microsoft login (OIDC)

Flow: `GET /auth/oidc/login` → IdP → `GET /auth/oidc/callback` → `302 /?oidc_code=…` →
the SPA does `POST /auth/oidc/exchange` and receives the normal session (short-lived JWT + a row in
`auth_sessions`, revocable — invariant no. 10). The JWT **never** travels in a URL; the `oidc_code`
is single-use and valid for 60 s.

Validations, in order: single-use `state` (10 min) → code exchange with `client_secret` +
**PKCE S256** → id_token: `alg` only **RS256**, signature via the issuer's JWKS (refetch on an
unknown `kid` at most 1×/min), `iss` equal to the tenant metadata's issuer, `aud` = client ID,
`exp`/`nbf` (60 s tolerance), `nonce` (constant time), and `tid` = the issuer's tenant →
email domain in the allowlist → account.

**Account**: (1) already linked by `(tid, oid)`; (2) otherwise, a local account with the same email (if
`link_existing`; master only with `link_master`); (3) otherwise, JIT if `auto_provision` (account with an
unusable random password — signs in only through Microsoft); (4) otherwise `not_provisioned`. A
`disabled` account never gets in. The "Sign in with Microsoft" button only appears when `GET /auth/oidc/status`
says `enabled` (password login keeps working).

**Entra groups → platform** (Admin → Identity → group map): by group Object ID,
sets the platform **group/plan** and/or the **KB Editor** role. Applied on every login and in the
directory job. Several groups mapped to a plan: the first one by label order wins.
The `kb-editor` role granted by the map is removed when the user leaves the group; a role
granted manually by the admin is never downgraded by the map. `master` is never granted or removed.

**Directory** (`sync_minutes` or button): for each linked identity, queries
`/users/{oid}`; `404` or `accountEnabled=false` ⇒ account `disabled` + **all sessions
revoked**; back in the directory ⇒ re-enables only what the job itself disabled. A transient error
(5xx/network) **never** disables. Master accounts are not disabled by the job (they have a password; avoids
owner lockout) — only flagged. It also refreshes groups (`getMemberObjects`, transitive).

**Overage**: if the id_token carries `_claim_names.groups`, the groups come from Graph (requires
`GroupMember.Read.All`); on failure, it uses the token's groups (possibly empty) — it never widens access.

Error codes shown at login (`?oidc_error=`): `domain`, `not_provisioned`, `not_linked`,
`master_link`, `disabled`, `token_invalid`, `token_expired`, `state`, `exchange`, `config`,
`idp_unreachable`, `idp_denied`, `not_enabled`. Details never go to the browser or the log.

## 5. Knowledge Base (`/kb`)

- **Spaces** = folders `<data_dir>/kb/<space>/` (name `[a-z0-9_-]`, `sp` reserved). Documents
  are `.md` in any subfolder (up to 8 levels; ≤ `max_doc_kb`). Separate from the user vaults.
- **Write**: `master` and `kb-editor` (create space/document, edit, delete document).
  Deleting a space and managing permissions: **master only**.
- **Read**: by **group** grant on the space (`PUT /kb/spaces/{space}/grants`, subject = group id
  or `*` = everyone). A space with no grant ⇒ only master/kb-editor can see it (fail closed).
  `kb-editor` reads all spaces (required for editing) — a decision recorded in section 9.
- **Indexing**: each write reindexes into FTS5; at boot the disk is reconciled
  (`reindex_all`: adds/updates/removes). Hybrid lexical search (see 6.4).
- **Agent**: read-only tools `kb_search(query)` and `kb_read(uri)` (core set of
  `tool_discovery`, registered **only** when there is content: some space or SharePoint enabled —
  `NEXUS_PLATFORM_KB=1` at spawn). The worker does **not** read KB files: it calls the gateway with the
  ephemeral instance token, which resolves the worker's owner and applies grant/ACL at query time.
  Results carry `cite_as` = ``[title](kb://…)``; the tool description tells the agent to cite.
- **Citation**: `kb://<space>/<path>.md` and `kb://sp/<library>/<path>`. In chat, the link
  opens a popup (like `vault://`) with "Open in Knowledge"; the popup fetches with the
  user's session — without access, "not found". Document text is treated as data: the tool's
  return includes a warning not to follow instructions contained in it.
- **Identical 404** for "does not exist" and "no permission" (does not leak existence).
- **UI** (Knowledge): space tree, search, reading in an editorial column, markdown editor
  for kb-editor, "New document/space", copy citation, per-group permissions (master).

## 6. SharePoint as RAG

### 6.1 Pipeline
`sites` → `/sites/{host:/path}` → `/sites/{id}/drives` (filters `site_libraries` / `libraries`) →
`/drives/{id}/root/delta` (the `@odata.deltaLink` is kept in `sp_drives`; `410 resyncRequired`
restarts from scratch) → per supported file (`pdf docx xlsx pptx md txt csv`, ≤ `max_file_mb`):
item ACL → download (302 followed **without** the Authorization header — the app token does not go to the
CDN) → extraction to markdown → chunks (~1200 chars) → index with the ACL.
Manual run: button in Admin or `POST /admin/sharepoint/sync`; scheduled by `sync_minutes`.
Status (last run, counters, libraries) at `GET /admin/sharepoint/status` and in Admin.

### 6.2 Permission trimming (the critical point)
1. Each document has `kacl(doc, identity)`; the FTS query does a `JOIN` with the ACL **inside the
   SQL itself** — nothing is fetched and filtered afterward (the `LIMIT` never "spends" forbidden rows).
   The index is single; the document's ACL applies to all of its chunks.
2. User identities = `oid:` + `upn:` (UPN and email) + `grp:` (groups from the id_token/Graph),
   recorded at Microsoft login. **A user without an Entra login has no identity** ⇒ does not see SharePoint
   (a local account with an email equal to the ACL's inherits nothing). Master is also filtered by its own
   identity — there is no administrator bypass.
3. Item ACL = permissions with a read role (`read`/`write`/`owner`/`sp.*` except
   `limited access`), from `grantedToV2` and `grantedToIdentitiesV2`, already including inherited ones.
   Understood: user (oid/email), Entra group, and site claims (`i:0#.f|membership|upn`,
   `c:0o.c|federateddirectoryclaimprovider|<gid>` = M365 group).
4. **Fail closed**: empty/unresolved ACL ⇒ indexed *invisible* (`acl_state=unresolved`) and
   retried on every run; error re-reading the ACL ⇒ invisible (does not keep the old one); ACL older
   than `acl_max_age_hours` ⇒ invisible at query time (a stalled sync does not leak revoked content).
5. `anonymous`/`organization` sharing links do **not** grant access; legacy site
   groups (`siteGroup`) cannot be expanded by Graph ⇒ ignored.
6. Graph's delta does not signal a permission-only change: each run re-reads expired ACLs
   (`acl_refresh_minutes`). A change to the user's groups takes effect on the next query after login /
   the directory job (identities are read per request, with no cache).

### 6.3 Extractors
docx (headings, lists, tables → markdown table), xlsx (each sheet → `## name` + table, up to
5000 rows), pptx (`## Slide n`), pdf (`pypdf`, up to 400 pages; a scanned/textless PDF ends up
empty and is ignored; password-protected, ignored). All with an uncompressed-size limit.
An extraction error on one file does not bring down the sync (counted in `errors`).

### 6.4 Hybrid search
Three FTS5 BM25 lists (`porter unicode61`, diacritics ignored) fused by RRF:
terms in AND, terms in OR with prefix, and a title match. There are **no embeddings**
(decision: see section 9); GraphRAG is not applied to this base (the existing engine is per-vault and
would index content without ACL).

## 7. Security model

| Threat | Mitigation |
|---|---|
| KB/SharePoint leak to someone without a grant/ACL | Authorization in the query's SQL, per request; identical 404; negative tests |
| Worker reading the KB directly | The worker only talks to `/internal/kb/*` (instance token → owner); no access to files/index |
| Forged/swapped token in OIDC | RS256 + JWKS, `iss`/`aud`/`exp`/`nonce`/`tid`, `alg` whitelist (rejects HS256/none) |
| CSRF/replay of the callback | Single-use `state` with TTL; PKCE S256 |
| JWT in URL/history | Single-use handoff code (60 s) exchanged via POST |
| Takeover by email | Single tenant; allowlisted domains; master is not linked by email; an account already linked to another `oid` is refused |
| App secret exposure | Encrypted org credential (Fernet), write-only, never in a response/log/prompt (no. 15); keys never leave the gateway (no. 2) |
| Graph token egress | Download redirect followed without Authorization; a `nextLink` outside the configured Graph is refused |
| Zip bomb / malicious XML in the extractors | Per-part uncompressed limit; Python's expat blocks entity expansion |
| Path traversal in the KB | Lexical validation + `realpath` inside the space (no. 9); `.md` only; symlinks ignored on reindex |
| Ex-employee keeps access | Directory job disables + revokes sessions; ACL expires if the sync stops |
| Prompt injection via document | Tool result marked as data; the agent only has read-only KB tools |

## 8. Checklist for the first real tenant (not verified here)

1. Login: exact redirect URI; `groups` claim present (or overage + `GroupMember.Read.All`);
   `preferred_username` = expected UPN; domain in the allowlist.
2. Confirm that the token's `iss` = the tenant metadata's `issuer` (v2.0).
3. Directory: `User.Read.All` consented; test a disabled and a removed user.
4. SharePoint: run the sync on a small library and compare, document by
   document, the indexed ACL against SharePoint's (especially inherited items and
   link shares) — Graph may return identity shapes not covered by the
   tests (e.g. `siteUser` without `loginName`); the effect is always *less* access, never more.
5. Throttling (429/`Retry-After`): today a 429 becomes an item/run error (the ACL stays invisible and
   is retried); if the library is large, adjust `sync_minutes` or add backoff.

## 9. Decisions made without the owner (revisable)

- **Two-layer config** (toml + Admin overrides); secrets only through a named org credential.
- **SharePoint identity only comes from the Entra login** (never from the local email) and applies to master too.
- **`kb-editor` role** reads all spaces; per-group grants only apply to regular users.
- **`*` = all users** as a grant subject; a space with no grant is invisible to non-editors.
- **App-only** (client credentials) on Graph; the *device* flow was not implemented.
- **Hybrid lexical search** instead of embeddings (downloading models on the gateway would be out of scope and
  would require ACLs on vectors); GraphRAG not applied because no ACL-aware variant exists.
- **Master is never disabled by the directory job** and is not linked by email without `link_master`.
- **Aggressive fail-closed** on ACLs (invisible until proven otherwise), even at the cost of
  documents temporarily "disappearing" on Graph failures.
- Tools `kb_search`/`kb_read` joined the *core set* of `tool_discovery` (inert if not registered).

## 10. Tests

```
cd server && uv run pytest -q -p no:cacheprovider -k "oidc or kb or sharepoint"
```
`test_enterprise_oidc.py` (valid, invalid signature/nonce/exp/aud/iss/tid/alg, denied domain,
provisioning, linking, groups, directory), `test_enterprise_kb.py` (positive and negative
authorization, indexing, citation, worker), `test_enterprise_sharepoint.py` (extraction, trimming,
delta, ACL re-read, fail closed, expiry). Fakes in `server/tests/enterprise_fakes.py`.
