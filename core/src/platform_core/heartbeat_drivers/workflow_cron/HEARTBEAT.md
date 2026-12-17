---
name: workflow_cron
description: Fires due cron triggers of enabled workflows
schedule: every 1 minute
enabled: true
---

Scans enabled workflows in the vault (`workflows/*.yaml`) and starts a run for
each `cron` trigger that is due. Scheduling is delegated to the same loom
engine that every heartbeat uses; the workflow service keeps no timer of its
own. Runs execute without an LLM unless a stage is of type `agent`.
