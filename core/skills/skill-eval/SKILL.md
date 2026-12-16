---
name: skill-eval
description: Test a candidate skill before adopting or promoting it - loads it via the registry, validates frontmatter, runs its pre-flight and one sample round, and checks description and triggers. Use when the user says "testar esta skill", "validar skill", "avaliar antes de publicar/promover", "skill-eval <name>". Skip when creating a skill from scratch (use skill-builder).
type: procedure
role: meta
platform: nexus
platform_version: "0.1"
nexus_status: stable
runs_on: any
nexus_authored_by: builtin
---

# skill-eval

Use after a skill was drafted (by `skill-builder`, by hand or cloned from the catalog) and before it is published or promoted to corporate. It reports; it does not rewrite the skill unless the user asks.

## Procedure

1. **Load**: `skills_list` to confirm the skill is in the registry and not marked unavailable, then `skill_view(name=...)`. If it does not load, report the reason returned and stop.
2. **Frontmatter**: check `name` equals the folder name and matches `^[a-z][a-z0-9-]{0,63}$`; `description` is one sentence with concrete trigger phrases (and "Skip when" if a neighbor skill exists); `type`, `role`, `platform: nexus`, `platform_version`, `nexus_status`, `nexus_authored_by`; `runs_on` is `any|server|device` and fits the work (machine/local files -> `device`, pure vault/text -> `any`); every `requires_keys` entry is UPPER_CASE and actually used as `$NAME` in the body.
3. **Safety**: scan body and extra files for embedded secrets/tokens, destructive shell (`rm -rf`, `curl | sh`), credential exfiltration, and tools named in the body that do not exist (compare with `skills_list`/known tool names; flag anything unknown).
4. **Pre-flight**: run the skill's own pre-flight block via `terminal` when it has one. Missing binary = a finding, not a failure of the eval; report the install hint.
5. **Sample round**: pick one realistic request from the description's triggers, follow the Procedure literally on a small example (use a scratch path; never touch user data), and note any step that is ambiguous, unrunnable or produces nothing verifiable.
6. **Trigger check**: write 3 prompts that should trigger it and 3 near-misses that should not (including its neighbor skills). Judge from the descriptions alone which skill would be chosen; flag overlaps.
7. **Report** as a table: check | result (pass/warn/fail) | evidence | fix. Finish with a verdict: *ready*, *ready with fixes*, or *not ready*.

## Promotion

- Publishing to the catalog runs an automatic gate (frontmatter, security scan, embedded secret) and creates an immutable version; promotion to corporate is an admin action with group access and a per-key credential decision. Tell the user that a *ready* verdict here does not replace that gate or the admin review, and that fixes must be made before publishing because versions are immutable.
- To apply fixes, hand over to `skill-builder`/`skill_manage` (`skill_view` first, then `patch`) only after the user agrees.

## Constraints

- Read-only by default: do not edit, delete or publish the skill under test.
- Never print credential values; refer to key names only.
- Do not mark *ready* if the sample round was not actually executed; say what was not verified.
