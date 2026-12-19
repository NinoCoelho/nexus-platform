# Licensing requirements (input for counsel)

> LEGAL REVIEW REQUIRED — This document is a draft and must be reviewed by
> qualified software/IP counsel (the repository is already public). It records business
> intent, not legal advice. The LICENSE draft implements these requirements.

**Owner (today):** Idemir Dias Coelho. Notice: `Copyright © 2026 Idemir Dias Coelho. All rights reserved.` No legal entity is referenced; copyright may later be assigned to a company.

**Model:** source-available + free community use + separate commercial license. **Not** OSI open source. No existing license (MIT, Apache, GPL, AGPL, SSPL, BSL, Elastic, FSL, PolyForm, ...) has been selected, copied or adapted; counsel decides whether to use one as a base.

## Free (Community License)

personal use · education · academic/non-commercial research · evaluation · proof-of-concept evaluation by commercial organizations (proposed **90 days**, needs legal review) · modification for permitted uses.

## Commercial license required

production use by a business · commercial deployment · paid consulting with Nexus as a material component · implementations delivered to paying customers · managed services · hosting for customers · SaaS · OEM · embedding in another commercial product · commercial redistribution · resale · other commercial exploitation.

## Required terminology

Use: *Source Available*, *Free for Personal Use*, *Free for Education and Research*, *Free for Commercial Evaluation*, *Commercial License Available*. Never: "open source", "OSS", an OSI badge, "free software". "Open source" is allowed only when describing third-party technology.

## Open questions for counsel (collected from TODO(LEGAL) in LICENSE / CLA)

1. Is the 90-day evaluation period enforceable and well defined (per organization, affiliates, restart)?
2. ~~Non-profit and government use~~ — owner decision 2026-12-18: **commercial** (not free beyond evaluation). Counsel to confirm wording.
3. Redistribution — owner decision 2026-12-18: **free, non-commercial redistribution allowed**. Counsel: how is a downstream recipient bound, and how do public forks fit?
4. Scope of "derivative works" vs user-authored vault content, skills and workflows.
5. Owner decisions 2026-12-18: **30-day cure** for a first curable breach (none for repeated/willful); governing law **United States, State of Delaware or New York (to be chosen)**. Counsel: confirm mechanics and the choice of state.
6. CLA: license vs assignment; moral rights (Lei 9.610/98); defensive patent termination.
7. Is a "change date" conversion to another license wanted? (Not currently intended.)
8. Legacy `core/src/nexus/` provenance and license (see IP-RELEASE-CHECKLIST, Ownership).
9. Third-party items in DEPENDENCY-LICENSE-AUDIT marked REVIEW / HIGH RISK / UNKNOWN.

## Header policy

Minimal header on **original** Nexus source (see the checklist for what is and is not stamped):

```
Copyright © 2026 Idemir Dias Coelho.
Licensed under the Nexus Community License 1.0.
See LICENSE for details.
Commercial use requires a separate license.
```

Never on: third-party or vendored code, generated files, lockfiles, build output, minified files, external assets, files where a header breaks parsing, or files of uncertain authorship.

## Owner-approved positions (2026-12-19)

The owner reviewed and **approved** the first four rows below on 2026-12-19. They are written into the LICENSE/CLA drafts and still marked `TODO(LEGAL)`: approval is a business decision, and counsel must confirm the legal wording. The last row (Master bot prompt) was decided later the same day.

| Item | Proposed position | Why | Alternative |
|---|---|---|---|
| Evaluation period (approved) | 90 days per organization (affiliates under common control count once), starting at first use; written extension allowed; new period only for a new major version | Long enough for a real proof of concept; the affiliate rule stops "reset by reinstalling" | 30 or 60 days; or one period per product, ever |
| CLA structure (approved) | Broad non-exclusive license + conditional assignment fallback + moral-rights waiver | Moral rights are inalienable in Brazil; a license covers relicensing and dual-licensing without scaring contributors | Mandatory full assignment (strongest for the Owner, hardest to get contributors to sign) |
| Change date (approved) | None in 1.0 | Keeps commercial licensing valuable; legacy BSL releases keep their own 2040 conversion | Add a rolling change date (e.g. each version converts to a permissive license N years after release) |
| Governing law (approved) | State of Delaware, USA | Standard, predictable contract law for software licenses | New York; or Brazil (if the Owner prefers a home forum) |
| Master bot prompt (`web/src/components/chat/bots.tsx`) — **done 2026-12-19** | Translated to English; the language rule now says "reply in the user's language, matching their most recent message" instead of "answer in Portuguese". Existing saved personas are untouched (the default is only written when the persona is empty). | Product behavior: test with real conversations in Portuguese and English | Keep it in Portuguese |
