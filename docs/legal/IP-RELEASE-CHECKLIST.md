# IP release checklist

> **DO NOT MAKE THE REPOSITORY PUBLIC UNTIL THE FINAL BOX BELOW IS MANUALLY APPROVED BY THE OWNER.**
>
> LEGAL REVIEW REQUIRED — This checklist supports, and does not replace, review by qualified software/IP counsel.
> Nothing in this repository has been declared legally safe to publish.

> **Status note (2026-12-18):** the GitHub repository `NinoCoelho/nexus-platform` was set to **public by the owner** before this checklist was completed. Everything on the default branch is therefore already visible. Treat the open items below as urgent, not as pre-release gates, and consider reverting to private until the HIGH items are resolved.
>
> **Urgent while public:**
> - ~~Business plan PDF tracked in the repo~~ — **removed from the tree** (PR #7, merged; the file is now git-ignored and kept only locally). It **remains in git history** (added in commit `5434679`) and in any clone or fork made before the removal, so treat its contents (ICP, go-to-market, pricing) as already disclosed. Remaining decision for the owner: accept that, or rewrite history and force-push (changes every commit hash; breaks forks and clones; not done).
> - `piper-tts` (GPL-3.0) is imported in-process; resolve per `DEPENDENCY-LICENSE-AUDIT.md` before distributing builds.
> - Internal references (private plan paths, `docs/` briefs, `tasks/`, agent `CLAUDE.md` files) are public. Review for sensitive content.
> - ~~No LICENSE on the default branch~~ — resolved by PR #7 (draft license installed on `main`; it remains a draft pending legal review).

## Ownership
- [ ] Copyright owner confirmed (Idemir Dias Coelho). Git history shows one author (404 + 5 commits, two display names, same email). Confirm both identities are the owner.
- [x] Contributors identified: none external (git history and owner confirmation, 2026-12-18)
- [ ] Contractor / employer IP assignments verified (any code written while employed or for a client, including at OPEX?)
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
- [ ] Dependency licenses audited (`DEPENDENCY-LICENSE-AUDIT.md`; every REVIEW / HIGH RISK / UNKNOWN item resolved)
- [ ] Commercial and security contacts configured (commercial: contact@nexus-platform.app, done; `[SECURITY CONTACT TO BE ADDED]` still open)

## Copyright
- [ ] Copyright notices installed (headers on original source)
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
- [ ] Secrets scan completed (manual regex pass: no live credentials in tracked files; only test fixtures. Run gitleaks/trufflehog on the full history before release)
- [ ] Exposed credentials rotated (none found; re-verify after the full-history scan)
- [ ] Git history reviewed (no `.env`/key files ever added; history NOT rewritten)
- [ ] Hard-coded local paths, internal hostnames and demo hostnames reviewed
- [ ] Security contact configured

## Repository
- [ ] README updated
- [ ] LICENSE installed
- [ ] NOTICE installed
- [ ] COMMERCIAL.md installed
- [ ] CONTRIBUTING.md installed
- [ ] CLA.md installed
- [ ] THIRD_PARTY.md installed
- [ ] SECURITY.md installed
- [ ] .gitignore reviewed
- [x] Website (`nexus-site`) updated to match (source-available wording; its public-audit rules revised)
- [ ] Internal docs reviewed for material not meant to be public (`docs/`, `tasks/`, `CLAUDE.md`, `core/CLAUDE.md`, private plan paths)
- [x] `tasks/lessons.md` / agent memory rule "never suggest the code is available" updated to match the decision

## Release
**DO NOT MAKE THE REPOSITORY PUBLIC UNTIL THIS BOX IS MANUALLY APPROVED BY THE OWNER.**

- [ ] APPROVED FOR PUBLIC RELEASE
