# IP release checklist

> **DO NOT MAKE THE REPOSITORY PUBLIC UNTIL THE FINAL BOX BELOW IS MANUALLY APPROVED BY THE OWNER.**
>
> LEGAL REVIEW REQUIRED — This checklist supports, and does not replace, review by qualified software/IP counsel.
> Nothing in this repository has been declared legally safe to publish.

> **Status note (2026-12-18):** the GitHub repository `NinoCoelho/nexus-platform` was set to **public by the owner** before this checklist was completed. Everything on the default branch is therefore already visible. Treat the open items below as urgent, not as pre-release gates, and consider reverting to private until the HIGH items are resolved.
>
> **Urgent while public:**
> - ~~Business plan PDF tracked in the repo~~ — **removed from the tree** (PR #7, merged; the file is now git-ignored and kept only locally). It **remains in git history** (added in commit `5434679`) and in any clone or fork made before the removal, so treat its contents (ICP, go-to-market, pricing) as already disclosed. Remaining decision for the owner: accept that, or rewrite history and force-push (changes every commit hash; breaks forks and clones; not done).
> - `piper-tts` (GPL-3.0): **mitigated 2026-12-19** — moved to an optional extra (`uv sync --extra tts`), so a default install has no GPL code and TTS degrades cleanly without it. It still runs in-process when installed, so **do not distribute builds or images that include the extra** until counsel decides (or Piper is isolated in a separate process or replaced). The owner's own server keeps it via `scripts/server-update.sh`.
> - Internal references (private plan paths, `docs/` briefs, `tasks/`, agent `CLAUDE.md` files) are public. Review for sensitive content.
> - ~~No LICENSE on the default branch~~ — resolved by PR #7 (draft license installed on `main`; it remains a draft pending legal review).

## Progress log (what is done, as of 2026-12-19)

- **Repository prepared** (PR #7, #8): draft `LICENSE` (Nexus Community License 1.0), `NOTICE`, `COMMERCIAL.md`, `CONTRIBUTING.md`, `CLA.md`, `SECURITY.md`, `THIRD_PARTY.md`, dependency license audit, README licensing section and badges, `.gitignore` hardening, package license metadata.
- **Copyright headers** installed on original source files (platform core, server, worker, web, admin, satellite, iOS, Chrome, scripts). Intentionally **not** stamped: legacy `core/src/nexus/`, `core/skills/`, vendored/generated/minified files, and about a dozen files whose text mentions "generated" (listed in PR #7's report; review for authorship).
- **CI guard** (`ip-guard` workflow, `scripts/check-ip.sh`): required legal files present, no "open source" branding for Nexus, no `®`, secret patterns, gitleaks on pull requests. Passing on `main`.
- **Owner decisions recorded** (2026-12-18/19), written into the LICENSE/CLA drafts and still pending counsel's wording: non-profit and government use needs a Commercial License; free non-commercial redistribution; 30-day cure for a first curable breach; 90-day evaluation per organization (affiliates count once); CLA as broad license plus assignment fallback; no change date in 1.0; Delaware governing law.
- **Repository language** is English (PR #8) except pt-BR/es locales, agent prompts and classifier fixtures (kept on purpose); Master bot prompt translated (PR #10).
- **piper-tts (GPL-3.0) mitigated** (PR #12, 2026-12-19): now an optional extra (`uv sync --extra tts`), not a default dependency. A default install contains no GPL code (verified in a clean environment; core 1033 and server 931 tests pass without it). TTS degrades cleanly when absent. The owner's server keeps it through `scripts/server-update.sh`. **Residual risk:** when installed, Piper still runs in-process with Nexus (see the open item under Licensing).
- **Business-plan PDF** removed from the tree (PR #7); still in history.
- **Legacy `nexus` repo**: `.mailmap` added and pushed (one author identity in `git shortlog`); BSL 1.1 status documented above.
- **Secrets** (PR #14, #15): full-history gitleaks scan of `nexus-platform`, the legacy `nexus` repo and the site repo found **no real credentials**; 11 reviewed false positives are in `.gitleaksignore`. The one hard-coded key in a signing test was verified to be a public key (no rotation needed). History was not rewritten.
- **Contacts** (PR #16): commercial and security reports both go to contact@nexus-platform.app (`COMMERCIAL.md`, `SECURITY.md`). A dedicated security address or GitHub private vulnerability reporting can be added later.
- **Site**: licensing page and source-available wording merged in the private site repo; URL allowlist fixed. (Site details are tracked in that repo, not here.)

**Still open and blocking** (everything unchecked below, grouped):
- *Counsel / owner decisions:* attorney review of the LICENSE, commercial model and CLA (26 `TODO(LEGAL)`); employer IP check; legacy `nexus` repo follow-ups (tag the last BSL commit, communication plan); trademark searches and branding; patent / pre-publication review; U.S. Copyright Office registration.
- *Dependencies:* resolve the remaining REVIEW / HIGH RISK / UNKNOWN items (PyAV's GPL FFmpeg codecs, pymupdf, skill packages); decide the Piper residual risk before shipping the `tts` extra.
- *Reviews not yet done:* external-code and source-ownership review (skills, files reported as uncertain); hard-coded local paths and hostnames; internal docs, `tasks/` and `CLAUDE.md` files for sensitive content.
- *Engineering checks not yet run:* iOS build and tests, Master bot manual test, real voice reply with the `tts` extra.
- *Final gate:* "APPROVED FOR PUBLIC RELEASE", owner only.

## Ownership
- [x] Copyright owner confirmed: Idemir Dias Coelho (owner confirmation 2026-12-18; the `NinoCoelho`, `Nino Coelho` and corporate-email identities in history are the owner)
- [x] Contributors identified: none external (git history and owner confirmation, 2026-12-18)
- [ ] Contractor / employer IP assignments verified (any code written while employed or for a client, including at OPEX?). The owner states the `corp.aepsc.com` commits were their own work from a former employer account and are unrelated to that employer; this still needs the employment contract / IP clause to be checked by counsel.
- [ ] External code ownership verified: `core/skills/*` bundled from other projects (e.g. `heygen-skills`, MIT, HeyGen) — see audit
- [ ] **Legacy `/nexus` repo** (github.com/NinoCoelho/nexus) belongs to the owner, who confirmed this code will replace it in that repo. Findings (read-only check):
  - It is **not OSI open source**: it is under **Business Source License 1.1** (licensor "Nino Coelho", change date **2040-05-04**, change license **Apache-2.0**, additional use grant allows production use except competing hosted/multi-tenant services). The older note in `tasks/lessons.md` calling it "open source" is inaccurate.
  - Already-published versions (23 tags, v0.8.0–v0.9.1 among them) stay under BSL 1.1 for everyone who received them, and convert to Apache-2.0 on the change date. The new Community License can only apply to new releases; it cannot retroactively revoke those rights. Counsel to confirm and to decide whether to keep the old tags public.
  - The new terms are **stricter** than the BSL grant (production use by a business now needs a commercial license). Existing users of the BSL versions may object; consider a communication plan.
  - **Employer risk:** 35 commits (2026-10-08 → 2026-12-03) were authored with a corporate email (`s405910@corp.aepsc.com`). Verify that no employer holds IP rights in that work (employment contract, IP assignment) before relicensing.
  - Same person under three more identities (`NinoCoelho`, `Nino Coelho`, a `bella-notes` host): confirm all are the owner. No external contributors found.
  - The repo `LICENSE` file will be replaced by this branch's draft; archive the BSL text (tag the last BSL commit) before overwriting.
  - `loom-framework` (a dependency) is also BSL 1.1 with the same licensor: confirm its terms permit Nexus users.

## Licensing
- [ ] Community License reviewed by attorney (all `TODO(LEGAL)` resolved)
- [ ] Commercial licensing model reviewed
- [ ] CLA reviewed
- [ ] Piper residual risk decided: before distributing any build, image or installer that **includes the `tts` extra**, either isolate Piper in a separate process, replace it with a non-GPL engine, or get counsel's written sign-off. Until then, ship without the extra. (Owner chose the optional-extra mitigation on 2026-12-19; isolation and replacement were deferred.)
- [ ] Voice reply tested with the extra installed on a dev machine (not run when the mitigation merged)
- [ ] Dependency licenses audited (`DEPENDENCY-LICENSE-AUDIT.md`; every REVIEW / HIGH RISK / UNKNOWN item resolved). **Inventory done** (1,641 items: 1,599 LOW, 34 REVIEW, 5 HIGH RISK, 3 UNKNOWN); **resolution pending** (piper-tts is now optional; PyAV's GPL FFmpeg build, pymupdf and the other REVIEW/HIGH RISK items remain).
- [x] Commercial and security contacts configured: both use contact@nexus-platform.app (the owner chose a shared address on 2026-12-19). A dedicated security address or GitHub private vulnerability reporting can be added later.

## Copyright
- [x] Copyright notices installed (headers on original source; see the progress log for exclusions)
- [ ] Source ownership reviewed (files reported as uncertain)
- [ ] U.S. Copyright Office registration prepared / completed

## Trademark
Searches (a human or attorney must run these; none were run by tooling):
- [ ] USPTO trademark search for "Nexus" (TESS successor / Trademark Search), plus INPI (Brazil)
- [ ] Broader common-law and web search (app stores, GitHub, npm/PyPI, domains)
- [ ] Software / AI / SaaS conflict review (classes 9, 42, 35)
- [ ] Conflicting marks evaluated
- [ ] Branding decision made; legal review before any filing

"Nexus" is a crowded name and must **not** be assumed protectable. No ®/™ symbols were found in tracked source (only matches were minified bundles). The ® must not be added unless a registration exists.

## Patent / pre-publication disclosure
Public disclosure may affect patent rights (deadlines vary by country). Before publishing, have counsel review these areas. This does not mean they are patentable:
- Persistent AI memory
- "Dreaming" / background consolidation
- Runtime skill creation
- Self-modifying / self-evolving capabilities
- Vault architecture
- Relational application generation
- Agent / database integration
- [ ] Pre-publication patent/IP review completed
- [ ] Decision made regarding any filings

## Security
- [x] Secrets scan completed — **full-history gitleaks 8.30.1 scan run on 2026-12-19** (all branches and commits, findings redacted): `nexus-platform` 432 commits, 12 findings; legacy `nexus` 660 commits, 3 findings; site repo 30 commits, 0 findings. **No real credentials found.** All findings triaged: obviously fake test strings in redaction tests (placeholder passwords and example AWS/GitHub-style tokens), regex comments, a minified JS bundle, a type annotation for a private-key field in a dataclass, and a Chrome extension *public* key. 11 are in `.gitleaksignore`. One cross-language signing test vector turned out to be a public key (see the next item).
- [x] Signing test vector resolved (2026-12-19). The owner was unsure what the hard-coded value in the test `verify_gateway_signed_vector` (`satellite/src-tauri/src/signing.rs`) was, so it was checked against the code instead: it is an Ed25519 **public** key, not a secret. Evidence: the decoded value is 32 bytes and its SHA-256 prefix equals the test's `kid` (the gateway derives `kid` that way in `server/.../signing.py`); treated as a private seed it does not match. The gateway's private seed is generated randomly per install (`secrets.token_bytes`) into `relay-signing.key` in the server data directory; that file is git-ignored and was never tracked or committed (checked across all history). Forging a command would need that seed, which is not in the repository. **No rotation required.**
- [x] Exposed credentials rotated: none found, so nothing to rotate (the one test key flagged by the scan is a public key; see above)
- [x] Git history reviewed: no `.env`/key files ever added, full-history secret scan clean (above); history NOT rewritten. The business-plan PDF and the corporate-email commits remain in history (see their items)
- [ ] Hard-coded local paths, internal hostnames and demo hostnames reviewed
- [x] Security contact configured (`SECURITY.md`: contact@nexus-platform.app)

## Repository
- [x] README updated
- [x] LICENSE installed (draft, legal review pending)
- [x] NOTICE installed
- [x] COMMERCIAL.md installed
- [x] CONTRIBUTING.md installed
- [x] CLA.md installed (draft, legal review pending)
- [x] THIRD_PARTY.md installed
- [x] SECURITY.md installed (contact: contact@nexus-platform.app)
- [x] .gitignore reviewed
- [ ] Internal docs reviewed for material not meant to be public (`docs/`, `tasks/`, `CLAUDE.md`, `core/CLAUDE.md`, private plan paths)
- [x] `tasks/lessons.md` / agent memory rule "never suggest the code is available" updated to match the decision
- [ ] iOS app builds and its tests pass (the English-translation edits to Swift files were made without Xcode)
- [ ] Master bot manual test with a live model: new account, chat in Portuguese and in English; replies follow the user's language and tools still work (PR #10)

## Release
**DO NOT MAKE THE REPOSITORY PUBLIC UNTIL THIS BOX IS MANUALLY APPROVED BY THE OWNER.**

- [ ] APPROVED FOR PUBLIC RELEASE
