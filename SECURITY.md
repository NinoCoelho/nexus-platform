# Security Policy

## Reporting a vulnerability

Please report suspected vulnerabilities privately to:

**[contact@nexus-platform.app](mailto:contact@nexus-platform.app)**

Put "SECURITY" in the subject line so it is triaged first. Please do not use public issues or pull requests for vulnerabilities.

Include what you found, affected component and version, reproduction steps,
and impact. Do not include real customer data or credentials.

Please **do not publicly disclose** an exploitable vulnerability (issues,
social media, blogs, conference talks) until a fix is available or a
coordinated disclosure date has been agreed with the maintainer. Good-faith
research that follows this policy and avoids privacy violations, data
destruction and service disruption is welcome.

*(TODO: add an acknowledgement and fix-time target once a contact and
process exist; do not promise one before then.)*

## Supported versions

Nexus is in active development and versions are not yet maintained in
parallel. Security fixes are applied to the **latest release** and to
`main`. Release tags follow `vX.Y.Z` (platform) and `satellite-vX.Y.Z`
(desktop satellite). *(TODO: confirm the support policy before public
release.)*

## Scope

Gateway (`server/`), worker (`worker/`), core engine (`core/`), web and
admin UIs, the desktop satellite, the iOS app and the browser extension.
Vulnerabilities in third-party dependencies should also be reported to the
upstream project.
