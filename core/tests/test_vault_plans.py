# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Parser/serializer for vault plan files."""

from __future__ import annotations

from platform_core import vault_plans as vp

SAMPLE = """---
id: 2026-12-17-ssh-rotation
title: "Rotate SSH keys: satellites"
status: approved
session_id: s1
current_phase: 1
created: 2026-12-17 14:00
owner: ana
---
## Context
Why and outcome.

## Phase 1: Discovery  <!-- nx:phase=1 gate=auto -->
- [x] List devices  <!-- nx:step=1.1 -->
Some hand-written note.
- [-] Skipped thing  <!-- nx:step=1.2 -->
- [!] Broken thing  <!-- nx:step=1.3 -->
- [ ] Open thing  <!-- nx:step=1.4 -->
**Exit check:** all reachable.

## Phase 2: Rotate (irreversible)  <!-- nx:phase=2 gate=user -->
- [ ] Rotate  <!-- nx:step=2.1 -->
**Exit check:** new keys work.

## Notes
Free section.

## Log
- 2026-12-17 14:02 step 1.1 done: 4 devices
"""


def test_parse_fields():
    p = vp.parse(SAMPLE)
    assert (p.id, p.status, p.session_id, p.current_phase) == ("2026-12-17-ssh-rotation", "approved", "s1", 1)
    assert p.title == "Rotate SSH keys: satellites"
    assert p.context == "Why and outcome."
    assert [ph.gate for ph in p.phases] == ["auto", "user"]
    assert [s.status for s in p.phases[0].steps] == ["done", "skipped", "failed", "open"]
    assert p.phases[0].exit_check == "all reachable."
    assert p.phases[1].name == "Rotate (irreversible)"
    assert p.log == ["- 2026-12-17 14:02 step 1.1 done: 4 devices"]
    assert p.extra_frontmatter == {"owner": "ana"}


def test_round_trip_stable_and_preserves_prose():
    once = vp.serialize(vp.parse(SAMPLE))
    assert "Some hand-written note." in once
    assert "## Notes\nFree section." in once
    assert "owner: ana" in once
    assert vp.serialize(vp.parse(once)) == once
    assert vp.parse(once).to_dict() == vp.parse(SAMPLE).to_dict()


def test_hand_edits_unmarked_steps_and_missing_gate():
    text = """---
title: Hand made
---
## Phase 1: A
- [ ] first
- [x] second  <!-- nx:step=1.1 -->
- [ ] third
## Phase 2: B  <!-- nx:phase=2 gate=bogus -->
- [ ] only
"""
    p = vp.parse(text)
    assert p.status == "draft" and p.current_phase == 1
    ids = [s.id for s in p.phases[0].steps]
    assert ids == ["1.2", "1.1", "1.3"] and len(set(ids)) == 3
    assert p.phases[0].gate == "user"  # missing gate -> safe default
    assert p.phases[1].gate == "user"  # invalid gate -> safe default
    assert p.phases[1].steps[0].id == "2.1"
    out = vp.serialize(p)
    assert "<!-- nx:phase=1 gate=user -->" in out
    assert out.count("<!-- nx:step=") == 4
    assert "## Log" in out


def test_unknown_status_falls_back_to_draft():
    assert vp.parse("---\nstatus: weird\n---\n## Context\nx\n").status == "draft"


def test_exit_check_not_duplicated():
    p = vp.parse("## Phase 1: A  <!-- nx:phase=1 gate=auto -->\n- [ ] x\n")
    once = vp.serialize(p)
    assert once.count("**Exit check:**") == 1
    assert vp.serialize(vp.parse(once)).count("**Exit check:**") == 1
