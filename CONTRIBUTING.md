# Contributing to Nexus

Nexus is source-available software (see [LICENSE](LICENSE)); it is not open
source. Contributions are welcome, on the terms below.

## Before you contribute

1. **CLA.** Before a substantial contribution can be accepted, you must
   agree to the [Nexus CLA](CLA.md). There is **no automated CLA system** at
   the moment: the maintainer will ask you to confirm your agreement in the
   pull request (for example, by a written statement in the PR thread) or
   by signing a copy, and will record it manually. Trivial fixes (typos,
   one-line corrections) may be accepted without one at the maintainer's
   discretion. *(TODO(LEGAL): define the acceptance mechanism and the
   threshold for "substantial".)*
2. **Use of contributions.** By contributing you confirm that your
   contribution may be used, modified, sublicensed and distributed in both
   the community/source-available edition and in commercial licenses and
   distributions of Nexus, as set out in the CLA.
3. **Only submit what you can license.** Do not submit code copied from
   other projects unless its license allows it, and tell us where it is from.
   Do not submit anything your employer owns without their permission.

## Process

1. Open an issue to discuss non-trivial changes first.
2. Branch from `main`; keep changes focused and small.
3. Match the surrounding code. Engine changes go in `core/src/platform_core/`
   (not in the frozen legacy tree `core/src/nexus/`; see [CLAUDE.md](CLAUDE.md)).
4. Add or update tests. Run them before you push:
   - Core: `cd core && uv run pytest tests -q` (`tests_nexus/` covers the frozen legacy engine and is
     not collected by default; run it explicitly with `uv run pytest tests_nexus`)
   - Server / worker: `uv run pytest server/tests worker/tests -q`
   - Lint: `uvx ruff@0.15.11 check --config pyproject.toml core/src/platform_core server/src worker/src`
   - Web: `cd web && npm run build` (i18n check + tsc), then every `npm run test:*` except `test:e2e`;
     Chrome extension: `node chrome/tests/run.mjs`
   - CI (`.github/workflows/ci.yml`) runs all of the above on every PR; `release.yml` reuses it as a gate.
   - Web: `cd web && npm run test:canvas` and `npm run test:dashboards`
   - Satellite: `cargo test` in `satellite/src-tauri`
5. Open a pull request describing what changed and why, and how you tested it.

## Code quality expectations

- Simple, readable code; fix root causes, not symptoms.
- No secrets, tokens or personal data in code, tests or fixtures.
- No new dependency without naming its license in the PR. Copyleft
  (GPL/AGPL/LGPL/SSPL), non-commercial and source-available licenses
  need prior approval (see
  [docs/legal/DEPENDENCY-LICENSE-AUDIT.md](docs/legal/DEPENDENCY-LICENSE-AUDIT.md)).
- Keep the copyright header on original source files you create (see
  [docs/legal/LICENSE-REQUIREMENTS.md](docs/legal/LICENSE-REQUIREMENTS.md)).
- Do not describe Nexus as "open source" in code, docs or UI copy.

## Security issues

Do not open a public issue for a vulnerability. Follow [SECURITY.md](SECURITY.md).
