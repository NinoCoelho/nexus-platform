# IP release checklist

> **DO NOT MAKE THE REPOSITORY PUBLIC UNTIL THE FINAL BOX BELOW IS MANUALLY APPROVED BY THE OWNER.**
>
> LEGAL REVIEW REQUIRED — This checklist supports, and does not replace, review by qualified software/IP counsel.
> Nothing in this repository has been declared legally safe to publish.

## Ownership
- [ ] Copyright owner confirmed (Idemir Dias Coelho). Git history shows one author (404 + 5 commits, two display names, same email). Confirm both identities are the owner.
- [ ] Contributors identified (none external found in git history)
- [ ] Contractor / employer IP assignments verified (any code written while employed or for a client, including at OPEX?)
- [ ] External code ownership verified: `core/skills/*` bundled from other projects (e.g. `heygen-skills`, MIT, HeyGen) — see audit
- [ ] **Legacy `core/src/nexus/`**: the older "nexus" engine is, per `tasks/lessons.md`, open source. Confirm which license it was published under, whether third parties contributed, and whether it should be in this repo at all. Relicensing is only possible for code the owner holds exclusively.

## Licensing
- [ ] Community License reviewed by attorney (all `TODO(LEGAL)` resolved)
- [ ] Commercial licensing model reviewed
- [ ] CLA reviewed
- [ ] Dependency licenses audited (`DEPENDENCY-LICENSE-AUDIT.md`; every REVIEW / HIGH RISK / UNKNOWN item resolved)
- [ ] Commercial and security contacts configured (`[COMMERCIAL CONTACT TO BE ADDED]`, `[SECURITY CONTACT TO BE ADDED]`)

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
- [ ] Website (`nexus-site`) updated to match (source-available wording; its public-audit rules revised)
- [ ] Internal docs reviewed for material not meant to be public (`docs/`, `tasks/`, `CLAUDE.md`, `core/CLAUDE.md`, private plan paths)
- [ ] `tasks/lessons.md` / agent memory rule "never suggest the code is available" updated to match the decision

## Release
**DO NOT MAKE THE REPOSITORY PUBLIC UNTIL THIS BOX IS MANUALLY APPROVED BY THE OWNER.**

- [ ] APPROVED FOR PUBLIC RELEASE
