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
