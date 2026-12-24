# ADR 0020

Backups are incremental and deduplicated: restic keeps them, and corral stores restic's files on a
target. S3, FTPS and FTP are adapters behind one interface. A restore is a plan that builds new
volumes and keeps the old ones.

Status: accepted on 2026-12-23, with encryption on by default and optional, secrets included, and
the verification schedule configurable. What is built is under "Build order".

## Context

The manifest already has `backups` (schedule, target, retention, `pre`, `verify`) and
`volumes.<name>.backup`, and until step 4 a manifest with `backups` was refused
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
4. Schedule, `pre` and retention. Built on 2026-12-23 ("As built: step 4").
5. Verification by restore, then the backup before a delete. Built on 2026-12-23 ("As built:
   step 5").

## As built: step 2

- `BackupEngine` has `store` and `read`. Step 4 added `snapshots`, `forget` and `prune`.
- restic runs with `--no-cache`, so what it reads back comes from the target. Its environment has
  only `PATH`, the repository's address and the password: corral's own holds the key of every
  stored credential. Its REST server is `backend/infrastructure/restic_server.py`, on a socket in
  a directory only corral can enter. It ends the command after six failed requests in a row,
  because restic alone would retry for 15 minutes.
- A repository is at `<prefix>/<stack name>-<first 8 of the stack's id>`.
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
- An upload cut by a kill leaves a `.part` file on an FTP target. Listings skip it, and the weekly
  prune removes the old ones (step 4).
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

## As built: step 4

The measurements are in `lab/README.md`, "Schedule, `pre` and prune for backups" and "Scheduled
backups in use".

The schedule:

- `corral-worker.service` keeps it, in a thread that takes a turn every 20 s
  (`domains/backups/clock.py`). The other worker cannot: one job can take it hours, and its stop is
  a kill.
- Each due time of a stack's backup, check or prune is a row of `backup_run`. A stack and kind have
  one `waiting` row, for the next due time or for one that has come and could not start. A turn that
  is cut, or a second clock, starts nothing twice.
- A run that cannot start yet waits in its row with the reason, and never in the queue, because a
  queued backup already holds its stack against an apply. While any operation of the `long` queue is
  open, the clock starts nothing.
- What needs somebody to act (a target that was deleted, a volume that is missing, a recovery key
  that was not downloaded) is `refused`, and is tried again every minute. A run that is still waiting
  when its next due time comes is `missed`, with its last reason.
- After downtime a run moves to its last due time. The runs in between leave no row. The apply of
  a schedule writes its rows itself (since step 5), so a worker that stops before its next turn
  loses none of its times.
- Each turn first puts back in the queue any open `long` operation that no worker holds and that is
  not queued. A killed worker can leave one, and nothing would start while it stays open.
- The time zone is read from `/etc/localtime` on each turn, because a process keeps the zone it
  started with. A local time that the clocks repeat is run once, and one that they skip is run the
  same distance later: 02:30 becomes 03:30.
- The prune is on Sundays at 04:00, for every stack that has backups, deleted ones included.
- A stack asks for attention when its last scheduled backup failed or was missed, when one that was
  due 10 minutes ago is refused or nobody has tried it, and when its newest check did not pass.

`pre`:

- Its commands run in every backup of a stack that declares them, by hand too.
- Incus cannot cancel an exec, and the command outlives corral's wait for it. So it runs under the
  instance's own `timeout -k 10 <limit>`, which the image has to have. busybox's `timeout` leaves the
  command's children running.
- When Incus has forgotten how a command ended, its exit code is lost. A resumed step runs the
  command again, which can overlap the first run. If the second end is lost too, the backup stops as
  `unknown` and freezes nothing.
- What it prints goes to the instance's root volume, and corral deletes it afterwards. An error keeps
  the last 1,800 characters of each stream, with the stack's secrets hidden. A dump belongs in a file
  on a volume that is backed up.
- A command can print a password the stack had before, from an old dump or config file. So corral
  keeps the replaced values of a secret, encrypted, and hides them too. Values replaced before this
  version are not known.

Before a backup copies anything, it removes what an earlier one left and then asks again whether the
pool has room. A backup refused for room is still opened when there is something to remove.

Checks and missing repositories:

- A check lowers a backup's level only when restic answers that its data is damaged or gone. When the
  target cannot be read, the check ends `unknown` and the level stays.
- Where corral has complete backups and the repository is not there, a backup, a retention, a prune
  or a delete fails and says so. corral starts no new repository in its place, because that would
  hide the loss. If it was removed on purpose, deleting the target clears its records.

Retention:

- It is the last step of a backup whose target is the one the manifest names. The backups on a former
  target stay until an admin deletes them.
- A backup taken by hand is neither counted nor deleted. The newest backup of all is kept, and so is
  the newest of the highest level reached: `verified` where one is, `readable` otherwise.
- A day, a week (from Monday) or a month belongs to the time a backup was due, in the host's zone.
- A backup becomes `deleting`, its snapshots are forgotten, and then its record is deleted. A cut or
  an error leaves it `deleting`, with the reason, and the next retention or prune goes on with it.
  Nothing restores from it meanwhile.
- Snapshots are forgotten by the backup's tag. A step that was killed and run again stored its volume
  twice, and the record names only the second.
- "Newest" goes by when a backup was taken. One taken while the host's clock was ahead stays the
  newest until that time comes.
- Retention leaves a backup alone while a restore reads it, and while an unfinished restore would be
  continued from it. An admin's delete is refused only in the first case. Retention, a delete and a
  restore each lock the backup's record before they decide.

The weekly prune:

- For each target the stack has backups on, it forgets the snapshots that no backup names, runs
  restic's prune, and removes the `.part` files that are over a day old. A snapshot set that is
  complete on the target and has no record in corral is kept, because corral's database may be an old
  copy.
- The age of a `.part` is measured against a file written at that moment on the same server, because
  vsftpd can answer in its own local time.
- Its last step deletes the records: those of the backups whose deletion it finished, and those of
  the scheduled backups that failed over 30 days ago. When an earlier step fails they stay, and the
  next prune visits the same target.
- It waits while a restore, into this stack or another, reads one of the stack's backups.
- A killed prune leaves an exclusive lock, so each restic command that changes the repository comes
  after an `unlock`, which removes the locks of dead processes of this host. `dump` and `snapshots`
  take no lock, and a restore can be planned during a prune.
- A repository with damage is not pruned. That is a failed prune, and the check is what says which
  backup is affected.

An admin deletes a backup with `DELETE /backups/<id>`. The last one on a target also prunes the
repository and removes its `.part` files of any age, because no weekly prune would visit it again.

A plan that changes only `backups`, `volumes.<name>.backup` or the description has no actions.
Applying it changes what the schedule does. The instances keep the number of the revision they were
made from, and a later plan compares the two manifests.

Covered by tests and not tried in the lab: a target that goes down during a check, a missing
repository, and a change of the host's clock.

## As built: step 5

The measurements are in `lab/README.md`, "Isolating a temporary copy of a stack" and "Verification in
an isolated copy".

Three things go beyond the decision above: `verify.acceptUnknownSpool` in the manifest, a second
canary for a copy with several services, and a check of the member's free memory.

The copy (`domains/backups/copying.py`):

- It is made from the manifest of the backup's revision, with the backup's secrets, on the stack's
  own member. Its name is `corral-verify-<first 8 of its id>`, and no stack may use that prefix or
  `corral-canary-`. Inside it, `${stack.name}` is still the original's.
- What it keeps is a list, in `docs/manifest.md`. A key that is not on the list refuses the copy, so
  a field added to the schema later cannot open a way out by being forgotten here.
- Its objects have `user.corral.stack=<the copy's id>` and `user.corral.copy=<the stack's id>` (ADR
  0009). A plan, a delete or a restore of the original does not see them. The inventory shows them
  with `copy_of`, and every direct write to one answers 409.
- A stack has one copy at a time. A partial unique index holds that as well as the check.
- A volume of the backup that no service with a ready probe mounts refuses the copy: nothing would
  say whether its data works.
- It books the disk and memory of the whole stack a second time, on the same member. A room, memory
  or spool that is too small, or unknown, refuses it before anything is made. The spool is the place
  where the member keeps an archive while it imports it, and only an unknown one can be accepted. The
  room is looked at again when the operation starts, because it may have waited in its queue, and the
  memory once more before the first instance.
- All its instances, and the canaries, are ephemeral: Incus deletes one when it stops.
  `cluster.evacuate=stop` alone was not enough, because restoring an evacuated member starts what the
  evacuation stopped. Nothing of a copy can start without a new question to the canary.

Isolation (`domains/backups/isolation.py`):

- The network is a managed bridge, `corral-verify`, without NAT or IPv6, whose resolver forwards
  nothing. An ACL of the same name drops what goes to the bridge's own address and allows only its
  subnet. The network and every instance's NIC both name the ACL: the network's rules come back when
  `incusd` restarts, and a NIC's only when its instance starts.
- The network and the ACL carry `user.corral.role=isolation` and stay between copies. Each
  verification writes them again, reads them back and refuses on any difference. It also refuses
  when an instance that is not the copy's uses the network.
- Incus shows a network's rules as they were written even when the firewall has none, so reading
  them back proves nothing. A canary does: a small instance on the same network that tries to reach
  the member's Incus, the bridge's address, the stacks' resolver and an outside name. A refused
  connection counts as reached. It first has to resolve its own gateway, or its silence means
  nothing.
- The canary also tries an instance of the original, when one runs on that member. A member whose own
  firewall is silent would otherwise look like an isolated network.
- The canary is asked before each service starts and once more after the last probe. When it reached
  something, or its answer is not understood, the services that already run are stopped at once, which
  deletes them, and the copy ends as `failed` or `unknown`. A second canary stands for another service of the
  copy, and has to be reachable: on a host with `br_netfilter` and Docker's FORWARD drop it is not,
  and the services could not reach each other either.
- An instance is read back before it starts. A device, a key or a profile that it was not made with
  stops it.
- `tcp` and `http` probes go through Incus's `port-forward`, which connects from inside the
  instance. corral checks first that the address is the instance's own, because Incus 7.5.1 does
  not. Nothing outside the network reaches the copy's address.
- The network is read on the member that the copy runs on. In a cluster each member has its own state
  of it.

The operations:

- `backup-verify` makes the copy and probes it. `verify-clear` removes it. The second is opened in
  the transaction that ends the first, whatever that end is. Both run on `long`. Neither holds the
  stack, except a `backup-verify` that is part of a delete.
- `verify-clear` waits for every Incus operation on the copy that is recorded or still running, and
  deletes nothing under one. It does not wait for commands: a probe that hangs ends with its instance.
  When the copy's member has left the cluster there is nothing to wait for or to delete.
- `verify-clear` goes to the front of the `long` queue. Two stacks can be due at once and the network
  holds one copy, so a verification first lets the removals that are open end. While any stack's copy
  is left, no other verification starts.
- When a removal does not end well the clock opens another every 10 minutes. After an hour the stack
  asks for attention. `GET /stacks` and `GET /backups` give the copies of stacks that are deleted or
  declare no backups any more in `copies_left`, and the panel shows them on the dashboard and in
  Copias.
- An error from Incus while a probe runs is `unknown`. The probe failed only when the service
  answered no, or when its instance is gone.
- The backup's secrets are read before the first step, so that they are hidden in every error. They
  may differ from the ones the stack has now.
- A scheduled check of a stack with `verify.restore` starts the newest backup. When no copy can be
  made, it reads the backup back instead and the backup says why it is no more than `readable`.

What each end does to the backup's level:

| End | Level | `verify_error` |
|---|---|---|
| Every probe passed and the canary was still silent | `verified` | cleared |
| The data read from the target is damaged | `stored` | cleared; `check_error` says it |
| A ready probe failed, on a member that is online | `readable` | set |
| Any other end, with every volume imported | at least `readable`; `verified` stays | set |
| Any other end | as it was | set |

A plain check that passes leaves a `verified` backup `verified`. An archive that corral cannot
rewrite, such as one with a tar feature it does not know, says nothing about the backup, and is not
counted as damage.

Deleting (`domains/stacks/deletion.py`):

- The delete of a stack with `backups` is a chain: `backup`, `backup-store`, `backup-check` or
  `backup-verify`, and `delete`. Each is opened in the transaction that completes the one before,
  and all of them hold the stack, whose status is `deleting`. An apply, a restore, another backup, a
  check or a prune is refused meanwhile.
- The first step of `delete` looks for every snapshot of the backup on its target. Nothing is
  stopped or destroyed before that. Any end before it leaves the stack with the status it had.
- A plan asks for less than the manifest with `last_backup`: `readable`, `stored` or `none`. It
  cannot ask for more. A plan that is refused because of the last backup lists the lower levels
  that could be had at that moment.
- When a delete is cut after it began to destroy, the next plan uses the backup that it took, if a
  volume is missing and no instance of the stack is left. Otherwise it takes a new one, as it does
  after an apply or a restore: a service that still runs may have written since.
- A stack whose first apply with `backups` did not complete has services and data but no applied
  revision that says how to back them up. Its delete is refused, and only `none` is offered.
- `GET /operations/<id>` has `stopped` on the last operation of a delete that ended before it
  destroyed anything. The CLI ends with that status, even though the operation itself completed.
- A delete plan made before this version is stale.
- A copy that is still being removed does not hold the delete, since it shares nothing with the
  stack.

Limits:

- A copy with a GPU, a USB or disk device, a NIC of its own, `raw.*` keys or a privileged container
  is refused. So is one in a project with `features.networks=true`, other than `default`.
- The canary shows what a container on that bridge reaches at that moment. Rules that are lost
  between two of its questions leave the copy open until the next one. An escape from the container
  is not covered.
- `verified` means no more than what the ready probes check. A database that starts with rows
  missing passes `pg_isready`.

- A copy whose instance disappears while it is probed counts as a failed probe, whether the service
  crashed or somebody evacuated the member. The backup goes down to `readable` until the next
  verification.

Not measured: Incus 7.5.1 running (its source was read), a member that joins while the bridge
exists, a member that reboots or leaves the cluster with a copy on it, a real Docker host, and OVN
networks.
