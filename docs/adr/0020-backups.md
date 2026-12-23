# ADR 0020

A backup is one encrypted archive per volume plus a description of the stack, streamed through
corral to a target. S3, FTPS and FTP are adapters behind one interface. A restore is a plan that
builds new volumes and keeps the old ones.

Status: proposed on 2026-12-23. Nothing here is built.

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

## Decision

### Targets

- **A target belongs to the cluster**, has a name, a kind and a prefix, and is managed by admins. A
  manifest names it. Its credentials arrive in a request body, are stored encrypted like the
  cluster's key, and are never returned.
- **One interface, `BackupTarget`**, in the backup domain:

  ```python
  class BackupTarget(Protocol):
      def check(self) -> None: ...                       # write, read back and delete a small file
      def put(self, path: str, data: BinaryIO) -> int: ...   # visible only once complete
      def open(self, path: str) -> BinaryIO: ...
      def list(self, prefix: str) -> Iterable[Entry]: ...    # path, size
      def delete(self, path: str) -> None: ...               # a missing file is success
  ```

  The adapters are in `backend/infrastructure/targets/`, one module per kind, and one registry maps
  a kind to its adapter and the schema of its settings. Encryption, file layout, schedule,
  retention and restore are outside them and never look at the kind.
- **One contract test suite runs against every adapter**, over real servers, and against the
  in-memory one that the domain's tests use. A new kind is a module, a registry line and a pass of
  that suite.
- **S3** uses `boto3` with a multipart upload, so the size need not be known. When the source
  failed halfway, no object and no open upload were left. The number of parts held in memory is
  capped: with the defaults and 64 MiB parts, a 400 MiB upload used 463 MiB. It takes an endpoint, a
  region and path-style addressing for servers other than AWS. An `http` endpoint has to be asked
  for explicitly.
- **FTPS** is explicit TLS, with the control and data channels both encrypted and the certificate
  checked against the system's CAs or one given with the target. The data channel resumes the
  control channel's TLS session: vsftpd's `require_ssl_reuse` reset Python's stock `FTP_TLS` and
  accepted the resumed one. A file is uploaded as `<name>.part` and then renamed.
- **FTP** is a separate kind. An FTPS target never falls back to it. The panel says on the target
  that its password crosses the network in clear.

### What a backup holds

- `<prefix>/<stack id>/<backup id>/<volume>.tar.zst.age` for each volume with `backup: true`, and
  `backup.json.age`, written last. A backup without that file is incomplete and is never restored.
- `backup.json` has the stack's name, its applied revision's YAML, its secrets, and each file's
  size and SHA-256. A restored database is useless without the password it was created with, and
  this lets a new corral rebuild a stack when the old one is lost.
- **Every file is encrypted with age (X25519) before it leaves corral**, for every kind of target.
  corral makes the key with the first target and stores it encrypted. The admin has to download the
  recovery key before the first schedule runs, because without it the backups are unreadable once
  corral's database is lost.
- **The data passes through corral.** Incus can upload to S3 by itself (`backup_s3_upload`), but
  that covers one kind, hands the credentials to the member and leaves the archive unencrypted.

### Taking one

1. Run each `pre` command. One that fails, or cannot be run, fails the backup.
2. Snapshot every volume, one right after the other, then copy each snapshot to a staging volume
   that has `user.corral.stack` and `user.corral.backup`, but not `user.corral.volume`, so a plan
   does not take it for the stack's volume.
3. Export each staging volume uncompressed. corral walks the tar as it passes and fails the file if
   the archive's end is missing, because Incus answers 200 before it knows. Then zstd, age and the
   target.
4. Compare the sizes on the target, write `backup.json.age`, and delete the snapshots and staging
   volumes.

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

### Restore

- **A restore is a plan** (ADR 0005), with an explicit map from each volume in the backup to a
  volume of the target stack. The target can be the same stack or another. The plan says which
  volumes it replaces and which secrets it sets.
- Applying it:
  1. downloads, decrypts and imports each archive into a new volume while the stack still runs. The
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
  means corral downloaded it, decrypted it and matched every SHA-256.
- `verified`, asked for with `verify.restore`, means that its volumes were restored to a temporary
  copy of the stack and that the copy's ready probes passed. The copy has its own id and names, no
  routes, and no way out of the member's bridge: it runs production's code on production's data,
  and must not send its mail or charge its cards. If that isolation cannot be put in place,
  verification does not start.
- Verification runs on the newest backup once a week, and before a delete.

### Delete

- Deleting a stack with `backups` takes a last backup, brings it to the level `verify` asks for, and
  only then destroys (ADR 0005, rule 8). The plan can skip this only by stating it.
- The backups of a deleted stack stay on the target, listed under its name, until an admin deletes
  them.

## Consequences

- Backup traffic crosses corral's host twice, and one stack is backed up at a time.
- Every backup is full. A change of one byte uploads the volume again. Incremental backups need
  another format, and would be another ADR.
- Three dependencies join the package: `boto3` (31 MB with `botocore`), `pyrage` (2 MB) and
  `zstandard`.
- Whoever holds the recovery key and the target's files can read every secret of every stack.
- An FTP server that cannot rename, or does not report sizes, fails `check` and cannot be a target.
- Only filesystem volumes are covered. Root disks are not: a stack's root is rebuilt from its image
  and files. Unmanaged instances keep the manual export of ADR 0015.

## Build order

1. Targets: the interface, the three adapters, their contract suite, the key and the panel page.
2. Backup by hand, up to `readable`.
3. Restore into the same stack and into another.
4. Schedule and retention.
5. Verification by restore, then the backup before a delete.

A manifest with `backups` is accepted from step 4. `verify.restore` is refused until step 5.

To measure before the step that needs it: an export and an import on another member through corral's
own address (2), a rename on a `dir` pool (3), and an ACL that isolates the copy while its probes
still work (5).
