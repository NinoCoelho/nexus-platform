# USES audit — accepted exceptions and burn-down

Record of findings from the USES audit (2026-12) that are **not fixed in the audit-fix
effort**, with the reason, plus the debt list to burn down. Fixed items live in git history
(`ci:` / `docs:` / `fix:` commits on the `uses-audit` branch), not here.

## Accepted exceptions

| Finding | Decision | Reason | Revisit when |
|---|---|---|---|
| `core/src/platform_core/config_schema.py` and `config_file.py` exceed the file-size guideline | Accepted | They are schema/serialization tables (one entry per `config.toml` key); splitting them scatters a flat lookup table without reducing complexity | A key family gets its own logic (validation beyond type/range) |
| `server/src/nexus_platform_server/db.py` exceeds the file-size guideline | **Pending split**, not accepted | Schema + migrations + queries in one module; a safe split needs its own change with the offboarding/connections/dashboards tables moved together | Scheduled; blocks nothing today |
| CORS `allow_credentials` for localhost origins | Accepted as a **local-first decision, pending owner confirmation** | The gateway/worker are loopback services driven by the local web UI, Chrome extension and satellite | Owner confirms, or the gateway is exposed beyond loopback by default |
| `verify=False` on outbound TLS | Accepted only where **behind an explicit human confirmation** | Self-signed/internal endpoints chosen by the user (connections, satellites); never a silent default | A call site that disables verification without a confirmation step is a bug |

## Burn-down list

### Lint baseline (ruff)
Root `pyproject.toml` → `[tool.ruff.lint.per-file-ignores]` lists every file that violated a rule
class when the config was introduced (173 files; 852 findings: ~445 `BLE001` blind-except,
~145 `B904` raise-without-from, 28 `B905` zip-without-strict, plus a handful of `B007`,
`F401`, `F811`, `E731`, `B012`, `B039`). New files and unlisted classes are checked in full.
Burn-down rule: touching a file → fix its classes and delete its entry. `B008` is ignored
globally (FastAPI `Depends` idiom). `core/src/nexus` (legacy) is not linted.

Real bugs hiding in the baseline worth prioritising:
- `core/src/platform_core/server/services/hitl_resume.py:376` — `return` inside `finally` (B012) silences exceptions.
- `core/src/platform_core/agent/context.py:198` — mutable `ContextVar` default (B039).
- `core/src/platform_core/server/routes/dream.py:210` — `re` imported twice (F811), harmless but a sign of copy-paste.

### Silent excepts
~445 blind `except Exception` sites (BLE001). Policy for the burn-down: each must either log
(`log.warning(..., exc_info=True)`), narrow the exception type, or carry a comment saying why
swallowing is correct (best-effort cleanup, optional feature probe). Start with the request path
(`server/routes`, `agent/loop`) before background/cleanup code.

### Long functions (>150 lines)
Not yet enumerated by tooling (ruff `PLR0915` is statement-based and was not enabled). Action:
add a one-off script/CI report listing functions >150 lines, then split by responsibility,
starting with route handlers and the agent loop helpers. Do not enable a hard gate until the
list is below ~10.

### Test gaps
- `core/tests_nexus/` (2231 tests) validates only the frozen legacy engine; it is no longer in
  default `testpaths`. Decide per area: port still-relevant cases to `core/tests/` or delete with `core/src/nexus`.
- Server integration tests are skipped without Docker (`-m integration`); CI does not provide Docker yet.
- No Python coverage measurement; `admin/` has no unit tests (only `tsc`+build in CI);
  `web` e2e (`npm run test:e2e`) is not in CI.
- Satellite (Rust) clippy/tests are owned by `satellite-linux.yml` / `satellite-desktop-check.yml`.

### CI/supply chain
- Actions are pinned by SHA with the tag in a comment. Several upstreams only publish
  floating major tags (`v4`, `v2`, `v6`): the SHA is the commit that tag pointed at on 2026-12-20.
  Bump deliberately (Dependabot for `github-actions` is a good follow-up).
- `dtolnay/rust-toolchain` is pinned to the `stable` branch head and still tracks the stable
  compiler; Cargo `rust-version` is 1.82. Pinning an exact toolchain was left out to avoid breaking satellite builds.
- `release.yml` reuses `ci.yml`; it must be dispatched from `main` so CI tests the same ref it releases.
