# CPU quota per worker

Each user has a worker process. A quota keeps one of them from taking the whole host.

Set the size in `platform.toml` (default 4 cores, 0 turns it off):

```toml
[workers]
cpus = 4
```

It needs Linux with cgroup v2 and a delegated systemd unit (systemd 254 or newer).
Add a drop-in for each gateway unit, for example
`/etc/systemd/system/nexus-platform-opex.service.d/cgroups.conf`:

```ini
[Service]
Delegate=cpu memory pids
DelegateSubgroup=gateway
```

Then `systemctl daemon-reload && systemctl restart nexus-platform-opex`.

Check: `cat /proc/<worker pid>/cgroup` ends in `/worker-<user id>`, and that group's `cpu.max`
reads `400000 100000`. Without delegation the gateway logs `workers run without a CPU quota`
and everything else works as before. Terminal containers run under docker and are not covered.

## Undo

Delete the drop-in, then `systemctl daemon-reload && systemctl restart <unit>`.
To keep the drop-in and only switch the quota off, set `[workers] cpus = 0` and restart.

## Related load settings

None of these has a screen in Admin; they are set in files. Admin > Workers only *shows* the
backlog (files waiting to be indexed, active and queued workflow runs).

| Setting | File | Default | Applies after |
|---|---|---|---|
| `[workers] cpus` | the instance's `platform.toml` | 4 (0 = no quota) | gateway restart |
| `[workflows] max_concurrent_runs` | each user's `config.toml` | 3 (0 = no limit) | worker restart |
| `[graphrag.embeddings] threads` | each user's `config.toml` | 0 (auto) | worker restart |

Leave `threads` at 0: with a quota in place the worker already sizes its thread pools to it.
Set a number only to hold back one user's worker while looking into a load problem.

Vault indexing into the knowledge graph also limits itself, with nothing to configure: a note is
indexed after 60 s of quiet (5 min at most while it keeps changing), only its latest version, and
data-table notes are left out of the graph. A worker restart inside that window leaves the note
stale in the graph until its next write or a reindex.
