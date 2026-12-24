# Backup and restore (disaster recovery)

A backup holds everything needed to run the same instance on another machine: the gateway
databases, the root secret (`jwt_secret`), signing keys, `secrets.env`, `platform.toml`, the
corporate KB, shared folders and every user home (vaults, history, credentials, sessions).

## Set up (Admin > Backup, master only)

1. **Recovery kit.** Generate and download it, and store it away from the server (password
   manager, safe). The server keeps only the public half. **Without the kit no backup can be
   restored.** Rotating creates a new kit for later backups; keep old kits for old backups.
2. **Destination.** Local folder, S3-compatible bucket (AWS, R2, B2, MinIO) or SSH/SFTP. For SFTP
   the server generates a key pair: add the public line to `authorized_keys` and confirm the
   host fingerprint. Use **Test**.
3. **Automatic backups.** Pick the frequency, then install the timer once on the server, as the
   user that runs the instance: `nexus-platform-backup --home <home> schedule install`
   (for a user without a login session also `loginctl enable-linger <user>`; on macOS it prints
   a crontab line). The Admin warns while the timer is not running.
4. **Retention** per destination: last N, daily/weekly/monthly, maximum age, maximum volume.
   The volume limit removes the oldest first and beats the other rules. Never removed: pinned
   backups, the newest copies (default 2) and backups of other instances.

## Command line

`nexus-platform-backup --home <home> <command>`: `init --kit-out kit.txt [--local-dir DIR]`,
`destination <id> local|s3|sftp …`, `create [--require-stopped]`, `list`,
`verify <id> [--key kit.txt]`, `retention …`, `schedule on|off|install|remove`,
`restore <id> --key kit.txt [--dir DIR]` (gateway stopped).

## Restore

**Stop the original instance first.** Two live copies duplicate schedulers, heartbeats,
workflows and Microsoft 365 polling. For a drill, tick *pause schedulers* (web restore only): the
copy then runs no schedulers, no automatic backup, and gets a new instance id, so it can never
write into or prune the original's backups.

- **On a running instance:** Admin > Backup > Restore. The backup is downloaded and checked
  (signature, decryption, hashes, databases), then the gateway restarts and applies it.
- **On a new machine:** `scripts/restore.sh --ref <version of the backup>`, open the address it
  prints and choose *Restore from a backup* (offered only while there are no accounts).
- **Command line only:** `scripts/restore.sh --ref <version> --from DIR --id ID --key kit.txt`.

A host that already has a recovery kit keeps its own `backup.toml` (keys, destinations, schedule,
retention) and backup history; only a new machine takes them from the backup.

The previous content is moved to `<home>/.pre-restore-<timestamp>` (delete it by hand once you
are satisfied). If the post-restore check fails, it is put back automatically. Paths under the
old home are rewritten; vault and chat contents are not changed.

After a restore, check:

- `public_url` is the same, otherwise satellites and phones have to pair again. Satellites whose
  token rotated after the backup also have to.
- Sessions and devices revoked after the backup are valid again: review them.
- Service units, reverse proxy, TLS and DNS are not recreated. The units and `NEXUS_*` variables
  of the old host are inside the backup under `host/`, for reference.
- Models, skill virtualenvs and caches are not in the backup (they download again) unless
  *include models* was on.
- Browser cookies may not work on another OS; Claude Code / Codex logins of the host do not travel.
- Folders outside the home (indexed GraphRAG folders, MLX models) are only listed as warnings.

## Without Nexus

The archive is a standard [age](https://age-encryption.org) file and the kit is an age identity:
`age -d -i kit.txt <id>.tar.gz.age | tar xz`.

## Limits

- Data moved to another volume through a link (a top-level entry of the home, a user home, or a
  folder directly inside it) is archived as content and restored as a normal folder. Other links
  pointing outside the home are listed as warnings and their content is **not** included.
- A local destination must be outside the home, or under `<home>/backups`.
- Damaged databases other than `platform.db` and `knowledge.db` are restored as they are, with a
  warning.
- Each backup is a full copy; there are no incrementals. Size the volume limit accordingly.
- A backup of a running instance is consistent per database, not across databases. For a planned
  migration stop the gateway and use `create --require-stopped`.
- The `.meta.json` next to each backup is readable without the kit and contains the instance
  name, public URL and the e-mail of who made it.
