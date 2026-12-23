# ADR 0020

Backups are incremental and deduplicated: restic keeps them, and corral stores restic's files on a
target. S3, FTPS and FTP are adapters behind one interface. A restore is a plan that builds new
volumes and keeps the old ones.

Status: accepted on 2026-12-23, with encryption on by default and optional, secrets included, and
the verification schedule configurable. What is built is under "Build order".

## Context

The manifest already has `backups` (schedule, target, retention, `pre`, `verify`) and
`volumes.<name>.backup`, and until this is built a manifest with `backups` is refused
(`docs/manifest.md`). The operator asked for S3 and FTP targets, with FTPS as the default and plain
FTP only on request (2026-12-23).

Measured on the lab on 2026-12-23 (Incus 7.8, `lab/README.md`):

- `POST .../volumes/custom/<v>/backups` with `Accept: application/octet-stream` streams the
  archive with nothing written on the member (`direct_backup`, also in 7.5.1). 300 MiB took 0.6 s.
- On btrfs that stream is consistent under a live writer. On a `dir` pool it is not: files written
  one after the other came out about 1,600 writes apart, and once a file came out empty.
- Exporting a snapshot directly (`<v>%2F<snapshot>`) on btrfs answers 200 with a truncated archive
  that holds only `backup/index.yaml`. On `dir` it works.
- A snapshot copied to a new volume is right on both. The copy takes the keys given in the request.
- An import keeps the `user.corral.*` keys of the source volume. `X-Incus-config` is ignored for
  volumes. Rewriting `backup/index.yaml` in the stream sets the keys at creation.
- An import onto an existing name is refused, and a truncated one fails and leaves no volume.
- A volume attached to a stopped instance can be renamed, and the instance's device follows it. A
  running instance blocks the rename.

## Full or incremental

| Strategy | Sent each time | To restore | Drawback |
|---|---|---|---|
| Full archive every time | Everything | One file | Seven dailies of a 100 GB volume are 700 GB |
| Full, then increments (tar, `btrfs send`) | The changes | The full and every increment since | One lost file breaks the chain, and `btrfs send` needs btrfs on both ends |
| Changed blocks (Incus NBD bitmaps) | The changed blocks | Depends on the store | Block volumes only; a stack's volumes are filesystems |
| Deduplicated chunks (restic, Kopia, Borg, Proxmox Backup Server) | Chunks not stored yet | Any backup by itself | Needs a periodic prune, and an exclusive lock while it runs |

**Deduplicated chunks, with restic.** Each backup is complete when read and incremental when sent, so
there is no periodic full to schedule and no chain to break. Measured with restic 0.20.0 on
2026-12-23, over the tar that Incus exports:

| Change since the last backup | Sent | Of |
|---|---|---|
| None (405 MB volume) | 2 MB | 405 MB |
| 500 database pages in 5% of the file | 16 MB | 315 MB |
| 10 MB appended | 13 MB | 315 MB |
| 3% of the rows of a SQL dump, and 20,000 new ones | 2.4 MB | 37 MB compressed |
| 500 pages spread evenly over the file | 284 MB | 315 MB |

The last row is the worst case: a chunk is about 1 MiB, so one changed page sends the whole chunk.
A busy database is backed up better by its dump (`pre`) than by its data directory.

restic was chosen because it is one static binary under a BSD licence, it has a documented protocol
for storing its files elsewhere, and its backups can be read without corral. Borg needs itself
installed on the target. Kopia cannot make a backup without encryption, and neither it nor restic
lists FTP among its backends.

## Decision

### The engine

- **`BackupEngine` is the domain's interface to the strategy** (store a stream, read one, forget,
  prune, check). restic is its one implementation, in `backend/infrastructure/restic.py`. A full
  archive or another tool would be a second one.
- **restic reaches the target through corral.** corral serves restic's REST protocol on a unix
  socket for the length of one command, and answers each request with a `BackupTarget`. So restic
  works with every kind of target, and never sees a target's credentials. A 90-line prototype did
  a backup, a restore, a prune and a full check.
- **This is the one place where the backend runs a process.** `check-incus-boundary` gets one named
  exception for that module. Its password travels in the environment, never in argv.
- **One repository per stack and target.** A prune locks one stack only, and deleting a stack's
  backups is deleting its repository.
- restic is pinned and checksummed when the package is built (39 MB, 13 MB compressed).

### Targets

- **A target belongs to the cluster**, has a name, a kind and a prefix, and is managed by admins. A
  manifest names it. Its credentials arrive in a request body, are stored encrypted like the
  cluster's key, and are never returned.
- **One interface, `BackupTarget`**, in `backend/domains/backups/port.py`: put, get (with a range),
  size, list and delete of small files, which restic keeps under about 20 MB. The adapters are in
  `backend/infrastructure/targets/`, one module per kind, and one registry maps a kind to its
  adapter and its settings. Engine, schedule, retention and restore never look at the kind.
- **`check` is written once, over that interface**: it writes a file, reads it back whole and by
  range, lists it and deletes it.
- **One contract test suite runs against every adapter**, over real servers. A new kind is a module,
  a registry line and a pass of that suite.
- **S3** uses `botocore`. It takes an endpoint, a region and path-style addressing for servers other
  than AWS. An `http` endpoint has to be asked for explicitly.
- **FTPS** is explicit TLS, with the control and data channels both encrypted and the certificate
  checked against the system's CAs or one given with the target. The data channel resumes the
  control channel's TLS session: vsftpd's `require_ssl_reuse` reset Python's stock `FTP_TLS` and
  accepted the resumed one. A file is uploaded as `<name>.part` and then renamed.
- **FTP** is a separate kind. An FTPS target never falls back to it. The panel says on the target
  that its password crosses the network in clear.

### Encryption

- **On by default, chosen when the target is created, and fixed from then on.** Changing it means
  another target, because restic's repository is made one way or the other.
- With it, the password of every repository comes from the cluster's recovery key. corral makes the
  key with the first target and stores it encrypted. An admin has to download it before a target
  is used, because without it the backups are unreadable once corral's database is lost.
- **Without it, the repository has restic's empty password.** The files are still in restic's
  format, but anyone who has them can read them with restic and no key. The panel says so on the
  target.
- The stack's secrets are encrypted with the recovery key on every target, including an unencrypted
  one. The volumes' contents are not.

### What a backup holds

- One restic snapshot per volume with `backup: true`, and a last one with the description. All have
  the backup's id as a tag. A backup without its description is incomplete and is never restored.
- The description has the stack's name, its applied revision's YAML, its secrets, and each volume's
  size. A restored database is useless without the password it was created with, and this lets a new
  corral rebuild a stack when the old one is lost.
- **The data passes through corral.** Incus can upload to S3 by itself (`backup_s3_upload`), but
  that covers one kind, sends everything each time, hands the credentials to the member and leaves
  the archive unencrypted.

### Taking one

1. Run each `pre` command. One that fails, or cannot be run, fails the backup.
2. Snapshot every volume, one right after the other, then copy each snapshot to a staging volume
   that has `user.corral.stack` and `user.corral.backup`, but not `user.corral.volume`, so a plan
   does not take it for the stack's volume.
3. Export each staging volume uncompressed into restic. corral walks the tar as it passes. If the
   archive's end is missing, it kills restic before the end of its input, so no snapshot is made:
   Incus answers 200 before it knows, and restic cannot tell a short input from a whole one.
4. Store the description, and delete the snapshots and staging volumes.

- Steps 1 and 2 are an operation that holds the stack, as an apply does. Steps 3 and 4 are a second
  operation that touches only the staging volumes, so a long upload does not block an apply. Both
  run on the `long` queue, in its own worker, one at a time.
- Each volume is as it would be after a power cut at that moment, and two volumes are a fraction of
  a second apart. A database that needs more has a `pre` that dumps it.
- On a `dir` pool the snapshot and the staging copy are full copies. A backup is refused when the
  pool has no room for them, or when its free space is unknown.
- A failed or interrupted backup removes its own staging volumes, by `user.corral.backup`, before
  the next one starts.

### Schedule and retention

- `schedule` is a five-field cron expression in the time zone of corral's host, which the panel
  shows with the next run. Each due time is a unique row, so it runs once. After downtime, only the
  latest missed run is made up.
- A scheduled backup needs no plan: it changes nothing the stack declares.
- A stack whose last scheduled backup failed or never ran says so in the stack list.
- Retention runs after a backup completes, and counts only completed ones. The newest completed
  backup is never deleted, nor is the newest verified one. `retention` defaults to `daily: 7`.
  corral chooses what to forget and names it to restic; restic's own policy is not used. A prune
  runs weekly, on the `long` queue.

### Restore

- **A restore is a plan** (ADR 0005), with an explicit map from each volume in the backup to a
  volume of the target stack. The target can be the same stack or another. The plan says which
  volumes it replaces and which secrets it sets.
- Applying it:
  1. reads each volume from restic and imports it into a new volume while the stack still runs. The
     owner's keys are rewritten in the stream, so the volume belongs to the target stack from its
     creation;
  2. stops the services that mount the volumes;
  3. renames the current volumes aside, renames the new ones into place and sets the instances'
     devices to them;
  4. starts the services and runs their ready probes.
- **The replaced volumes are kept**, with a key that names the restore. The stack's page shows them
  with their size. Deleting them, or swapping them back, is another plan.
- Into the same stack, the current secrets stay. A plan warns when the backup's differ. Into
  another stack, the secrets it declares under the same names are set from the backup.

### Verification

- A backup is `stored`, `readable` or `verified`. `stored` means that step 4 passed. `readable`
  means that restic read back every byte the backup needs and matched its hashes.
- `verified`, asked for with `verify.restore`, means that its volumes were restored to a temporary
  copy of the stack and that the copy's ready probes passed. The copy has its own id and names, no
  routes, and no way out of the member's bridge: it runs production's code on production's data,
  and must not send its mail or charge its cards. If that isolation cannot be put in place,
  verification does not start.
- **When it runs is the manifest's to say**: `verify.schedule` is a cron expression, as for backups,
  and `verify.beforeDelete` is a boolean. The defaults are `0 5 * * 0` (Sundays at 05:00) and `true`.
  `verify` absent means `readable` on that same schedule. It always takes the newest backup.

### Delete

- Deleting a stack with `backups` takes a last backup, brings it to the level `verify` asks for, and
  only then destroys (ADR 0005, rule 8). The plan can skip this only by stating it.
- The backups of a deleted stack stay on the target, listed under its name, until an admin deletes
  them.

## Consequences

- Backup traffic crosses corral's host twice, and one stack is backed up at a time.
- Every byte of a volume is still read and hashed each time, even when little is sent.
- A damaged chunk damages every backup that shares it. `readable` is what finds it.
- `botocore` (29 MB) joins the package now, and restic (39 MB) with the engine.
- Whoever holds the recovery key and the target's files can read every secret of every stack. On an
  unencrypted target, the files alone are enough to read the volumes.
- An FTP server that cannot rename, report sizes or resume a download fails `check` and cannot be
  a target.
- Only filesystem volumes are covered. Root disks are not: a stack's root is rebuilt from its image
  and files. Unmanaged instances keep the manual export of ADR 0015.

## Build order

1. Targets: the interface, the three adapters, their contract suite, the recovery key and the panel
   page. Built on 2026-12-23.
2. The engine and backup by hand, up to `readable`. Built on 2026-12-23 ("As built: step 2").
3. Restore into the same stack and into another. Built on 2026-12-23 ("As built: step 3").
4. Schedule and retention.
5. Verification by restore, then the backup before a delete.

A manifest with `backups` is accepted from step 4. `verify.restore` is refused until step 5.

To measure before step 5: an ACL that isolates the copy while its probes still work.

## As built: step 2

- `BackupEngine` has `store` and `read`. Forget and prune come with retention (step 4).
- restic runs with `--no-cache`, so what it reads back comes from the target. Its environment has
  only `PATH`, the repository's address and the password: corral's own holds the key of every
  stored credential. Its REST server is `backend/infrastructure/restic_server.py`, on a socket in
  a directory only corral can enter. It ends the command after six failed requests in a row,
  because restic alone would retry for 15 minutes.
- A repository is at `<prefix>/<stack name>-<first 8 of the stack's id>`.
- A backup by hand runs no `pre` command: those are declared under `backups`, which a manifest may
  carry from step 4.
- The three operation kinds are `backup` (holds the stack), `backup-store` and `backup-check`. The
  second is created in the transaction that completes the first, so a worker that dies between
  them leaves an operation to resume. Neither changes the stack's status.
- A copy that an interrupted step left is deleted and made again, unless the Incus operation that
  made it is known to have succeeded: Incus lists a volume before its copy is complete.
- After a step that failed, the backup's copies and snapshots are removed at once. After one whose
  end is unknown nothing is touched, and the next backup of the stack removes them.
- A pool whose driver shares blocks (btrfs, zfs, ceph) needs 1 GiB free. Any other needs twice the
  volumes' size.
- A check that could not read the target leaves the backup's level as it was and records why. One
  that read something different sets it back to `stored`.
- Deleting a target is refused while an operation uses it, and removes corral's record of its
  backups.
- `corral-worker-long.service` runs the `long` queue. A stop gives the worker 20 s and then kills
  it with restic; the next start resumes the step. Measured in the lab: the backup was stored 58 s
  after the kill.
- An upload cut by a kill leaves a `.part` file on an FTP target. Listings skip it. Removing old
  ones belongs to the prune of step 4, with the snapshots that no description names.
- The Incus extensions these calls need are in the required list: `custom_volume_backup`,
  `direct_backup`, `backup_compression_algorithm`, `storage_api_volume_snapshots` and
  `storage_api_local_volume_handling`.

## As built: step 3

- A restore is a plan of kind `restore`. Applying it opens `restore-import` on the `long` queue
  and, in the transaction that completes it, `restore` on `operations`, which does the swap. Both
  hold the stack, whose status is `restoring` meanwhile. A plan with nothing left to import opens
  `restore` alone.
- A long worker that dies after `restore-import` completed and before it queued `restore` leaves
  it pending, and the other worker has no reason to start again. So a worker that starts also
  queues a pending operation of a restore when the operation before it completed on one of its
  own queues.
- A restore's id is the id of its first plan. A stack's volumes are told apart by their keys. The
  one in use has `user.corral.volume`. One being imported has `user.corral.restore` and
  `user.corral.role` and is named `corral-restore-<first 8 of the id>-<n>`. A replaced one has
  `user.corral.replaced` and `user.corral.role` and is named
  `corral-replaced-<first 8 of the id>-<n>`.
- The import is one request to the member's own address. Its body is the archive as restic gives
  it, with `backup/index.yaml` rewritten on the way: the volume's name, corral's keys, its size
  and its id map. The rest of the archive goes as it was stored. corral rewrites the index only
  when the archive's first block is a plain ustar header with that name, which is what Incus
  writes (lab, 2026-12-23). Python's tar reader and Go's read pax records and older headers
  differently, so any other first block is refused. An index with a key written twice, or with a
  key that is not a plain name, is refused too.
- Incus takes the end of the request for the end of the archive, and unpacks one cut at a file
  boundary as if it were whole (lab, 2026-12-23). So the archive's last two blocks are sent only
  after the bytes read matched the count and the hash recorded when the volume was stored, and
  restic ended well. Otherwise the connection is closed with the request unfinished, and Incus
  makes no volume.
- An imported volume gets its files' owners from `volatile.idmap.last` in the index. The copy a
  backup makes keeps its source's, and the backup records it for each volume. A backup taken
  before this has none recorded and is not restored: take another.
- A volume counts as imported once its Incus operation is known to have succeeded and the volume
  is read back. Incus holds a delete that arrives during an import until the volume is extracted,
  then deletes it, and the import still ends in success (lab, 2026-12-23). A failed import leaves
  no volume. A volume whose operation is gone is deleted and imported again, as step 2 does for
  copies. While the operation still runs, the step ends unknown and deletes nothing.
- An import that Incus accepted may have no record, when the worker died before it wrote one. Its
  operation names the volume and the member and cannot be cancelled (lab, 2026-12-23). So before a
  step deletes a volume nobody vouches for, it looks for a running import of that volume, records
  it and waits for it. When that import fails, the step reads the volume again before it deletes
  one, because a failed import takes its volume with it. After a restart of `incusd` there is no
  operation and a partial volume, and the delete is right.
- The swap renames the current volume aside and the imported one into its name, and changes the
  keys of the one it kept. The imported volume becomes the stack's in a step of its own,
  `mark-placed`, after the devices name it and the secrets are set. A cut can fall after any of
  the four writes, so each step reads the three names and does what is missing. Any other state
  fails the step before it writes.
- `mark-placed` records the volume as in place. After that no step or plan of the restore reads
  the three names again, so a restore that failed at a probe is continued even when the volume it
  kept has been deleted.
- A change of keys is a `PUT` with `If-Match` on the read that checked them, and is read back. A
  rename and a change of keys refuse a volume with any role other than the one the step expects.
- A disk device is changed only on a stopped instance, and only to a volume that is there: a change
  Incus refused on a running instance took the mount away from it (lab, 2026-12-23). A stopped
  instance's device follows a rename, so `point-devices` mostly finds nothing to do.
- A restore that failed or ended unknown is continued with a new plan. It imports what is missing,
  lists every step of the swap, starts the services the earlier operation stopped and probes them.
  It reads the backup again only when a volume is still to import or a secret still to set, so a
  cut swap is finished with the target down. A secret counts as set while its record says that
  this restore set it. The plan is refused when the stack's volumes are no longer the ones the
  restore maps, and when it would have to read a backup whose record is gone. Only a stack's
  latest restore is continued: an older one would put its backup over what the later one put in
  place.
- A restore stops a service and may fail before it starts it again. Any later restore plan of
  that stack, new or continued, starts and probes every service that a restore stopped and that
  no operation has started since.
- A failed import puts the stack back to the status it had when that plan was applied.
- While a volume carries a restore's keys, an apply plan of that stack is refused. The imported
  volume carries them until `mark-placed`, so a swap that stopped at a device or at a secret holds
  the stack until it is continued. Replaced volumes are no part of what a plan observes.
- What a restore left or kept is deleted by a plan of kind `restore-clear`. It is refused once the
  swap began and did not finish, and while an instance mounts a volume it would delete. It is
  refused while Incus still imports one of them, and its step looks again before it deletes. A
  volume that was imported and never renamed is not a swap that began. The plan is also refused
  while the stack's latest restore still has a kept volume and has not recorded every volume as
  in place, because the answer to its last write may have been lost. An older restore is never
  continued, so what it kept is not held for it.
- A stack's delete plan deletes its restores' volumes with the rest. Incus holds the delete of
  one it is still importing until the extraction ends, as measured above.
- A description is used only when it names the backup and the stack that the backup's record
  names. The operation reads it first, for the secrets that an error must not show. When that
  read fails, the operation reads nothing else of the backup.
- A stack corral runs for itself, such as a member's ingress, is not restored into.
- Into the stack the backup came from, the secrets stay and the plan notes the ones that differ.
  Into another stack, the secrets it declares under the same names are set from the backup,
  generated ones included. That plan is refused when the stack has instances, because they were
  made with the current values.
- The plan books each volume's declared size on its pool, and notes an archive that is larger
  than the volume it goes to.
- Incus first writes the whole archive to the target member's backups directory. Where the member
  has `storage.backups_volume`, the plan books the largest archive against that volume's quota
  less what it uses, and is refused when it does not fit. Where it has none, the directory is on
  the member's own disk, and Incus's API does not give the free space there. A backups volume with
  no quota, or whose use is not measured, is unknown in the same way. The plan is then refused
  unless the request carries `accept_unknown_spool: true`, and a plan made so says it in `spool`.
  The refusal carries `spool` too, and the panel offers the acceptance as a checkbox when the
  free space in it is null. A plan that continues a restore holds what an earlier plan of that
  restore was allowed.
- When the target does not answer as a plan is applied, the apply answers 503 and the plan stays
  `ready`.
- The required extensions gain `backup_override_name` and `storage_api_volume_rename`.
- Not built: swapping a replaced volume back.
