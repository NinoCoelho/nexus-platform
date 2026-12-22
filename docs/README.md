# Normative contracts

These documents are the source of truth. **Code does not deviate from them without updating them first** (plan §12.2 rule: contract before code).

| doc | governs |
|---|---|
| [bridge-protocol.md](bridge-protocol.md) | worker↔satellite protocol (frames, versioning, credential ticket, end-to-end cancel) |
| [tools-classification.md](tools-classification.md) | which tools exist in the worker vs only on the satellite — security by physical absence |
| [pending-ops.md](pending-ops.md) | `pending_local_op` lifecycle (park, dequeue, mutable confirmation, per-device routing, expiry) |
| [skills-lifecycle.md](skills-lifecycle.md) | skill states and permissions (private → org → permissioned) |
| [architecture.md](architecture.md) | gateway, workers, UDS, quota and the 12 invariants |
| [chrome-extension.md](chrome-extension.md) | remote Chrome extension: installation, security, `/ext/*` routes, page tool |
| [enterprise-identity-kb.md](enterprise-identity-kb.md) | Entra ID login (OIDC), global KB `/kb`, SharePoint as RAG with permission trimming |
| [offboarding.md](offboarding.md) | account offboarding, handover to another user, deletion, audit, and what it does not guarantee |
| [prompt-injection.md](prompt-injection.md) | prompt-injection guard: untrusted-content marking, taint gate for risky tools, exfiltration filter, limits |
| [satellite-servers.md](satellite-servers.md) | practical guide to installing, configuring and operating the satellite on servers |
| [fase1-brief.md](fase1-brief.md) | execution brief for phase 1 (self-contained) |
| [fase2-brief.md](fase2-brief.md) | execution brief for phase 2 (bridge + satellite, in slices 2a/2b/2c) |

The keywords **MUST / MUST NOT / MAY** follow RFC 2119.
