# Skill lifecycle (private → org → permissioned)

**MUST / MUST NOT / MAY** follow RFC 2119.

## States

```
private ──publish (automatic gate)──► published (catalog) ──clone──► cloner's private
                                              │
                                   admin promotes (groups + credentials)
                                              ▼
                                         corporate ──(demote)──► published
```

- **private** — lives in `<home>/.nexus-platform/skills/<name>`; visible only to the owner (and to the admin, who reads everything).
- **published** — the owner publishes; the automatic gate (valid frontmatter, `guard` scan, embedded secret blocks) creates an **immutable** version in `data_dir/skill-catalog/<name>/v<N>/`. Any user can **clone** it.
- **clone** — private, editable copy, with `.origin.json` (name + version). A new published version ⇒ "update available"; updating overwrites local edits only with confirmation. **The clone never receives credentials**: the user creates their own with the `requires_keys` names.
- **org (corporate)** — the admin promotes, choosing **groups** (or everyone, `*`); copy in `data_dir/org-skills/<name>`, editable only by the admin. Access = individual grant ∪ the user's group `org_skill_access`.
- **Credentials at promotion** — for each `requires_keys` key the admin chooses: (a) **promote** to the corporate store (copies the publisher's credential, encrypted, or uses a typed value) with a grant to the skill; or (b) **don't promote** — whoever runs it uses their own credential. The user's own credential wins over a corporate one with the same name.
- Everything (publish, clone, promote, demote, access) is recorded in `skill_catalog_audit`.

API: user `/api/catalog` (publish, list, clone, updates, withdraw); admin `/admin/catalog` (promote, access, demote).

## Isolation

- A regular user **DOES NOT SEE** other users' private skills: separate namespaces and paths, strict `realpath` inside their own `USER_HOME` (invariant #9).
- The admin reads all; the backoffice has a catalog board with state, grants and usage.

## Org skill sync

- Materialized in the user's home (`skills/<name>` with an `.org-managed` marker; sync at worker spawn). The sync only touches folders with the marker — a user skill with the same name is never overwritten or deleted.
- **Revocation = removing the grant ⇒ the next sync removes the file.** No permanent local cache.
- User skills always go through `guard.py` (user/agent tiers). Org skills go through human review at promote time.

## Plans

- Plan flag `can_create_skills` (invariant #5: plan = quota + permission group).
- Without the flag: the registry only has builtin/org-granted and `skill_manage` is not advertised.
- Org skills are advertised in the prompt (name + blurb) per grant; the body comes via `skill_view` in the turn — nexus's progressive disclosure, no change of mechanism.

## Resolution in the turn

```
turn skills = builtin ∪ org-with-grant ∪ user's-private
```

Server-side, deterministic, auditable resolution: promote/demote/grant are recorded in the control plane's ledger.

## Credentials (close companion)

`user` scope (the user's area on the server) and `org` scope (assigned to a plan/skill, resolved server-side, **never** in a prompt/transcript). Satellite access to a site secret: only via a single-use ticket (bridge §8).

## Where the skill runs (`runs_on`)

Optional frontmatter `runs_on: any | server | device`:

- `device` — needs the user's computer (default for `requires: satellite` or skills that use machine tools).
- `any` — independent of the machine; with no satellite, `terminal` runs in the server's sandbox **without asking** (plan with `can_server_terminal`).
- `server` — same as `any` in dispatch (a connected satellite still wins).
- Without the field and without machine tools: `any`. Invalid value: the skill is ignored (logged), never widened.

The "active" skill is the last one opened with `skill_view` in the session; the worker reports the value to the gateway in the dispatch body. A refusal on the satellite never falls back to the server (docs/server-terminal.md).
