# Licensing requirements (input for counsel)

> LEGAL REVIEW REQUIRED — This document is a draft and must be reviewed by
> qualified software/IP counsel before public release. It records business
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
2. Non-profit and government use: community or commercial?
3. Redistribution: allowed free of charge at all? How is a downstream recipient bound?
4. Scope of "derivative works" vs user-authored vault content, skills and workflows.
5. Cure period, termination survival, governing law and venue (Brazil / US).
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
