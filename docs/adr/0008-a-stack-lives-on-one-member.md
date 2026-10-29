# ADR 0008

In v1 a stack lives on one member, on that member's bridge and local storage. Moving it is a
planned operation.

## Context

In an Incus cluster:

- a `bridge` network is per member, so instances on different members cannot reach each other
  through it;
- cross-member networking needs OVN;
- local pools (zfs, btrfs) hold a volume on one member only;
- shared storage needs Ceph or LINSTOR.

Both OVN and shared storage are real infrastructure to run, and a team cluster of two or three
servers rarely needs them.

## Decision

- **All of a stack's instances and volumes are on the same member.** `placement` names a member
  or a cluster group. With a group, corral picks the member with the most free *booked*
  capacity, once, at create time, and records it.
- Services in a stack reach each other by name on the member's bridge (`<instance>.incus`).
  `${services.db.host}` in a manifest renders to that name.
- **A move is an operation, not an automatic reaction.**
  1. Stop, and back up when the stack declares backups.
  2. Copy the volumes and instances to the target member.
  3. Start and wait for readiness.
  4. Rewrite the routes and DNS.
  5. Delete the source only after the target is verified ready.

  A timed-out step leaves the source in place.
- **Evacuating a member** (to remove or service it) is a list of moves that the operator reviews,
  not `incus cluster evacuate`'s automatic behaviour.
- **Usage comes from the volume state API, never from `du` or `df` inside an instance.** On
  btrfs the API reports physical usage, with reflinked data counted once (where `du` counted it
  twice), and the quota is enforced. Inside an instance, `df` shows the whole pool. A root volume
  reports only its change from the image, so corral always sets a root `size`. A `dir` pool
  reports no usage and does not enforce quotas, so on `dir` a volume's usage is unknown, and its
  `size` is a booking, not a limit (measured 2026-10-12, PLAN 0.6).
- **Image volumes have no state endpoint** (Incus answers 400 "Invalid storage volume type"),
  and `dir` pools create none (measured 2026-10-12). They book nothing, and their space shows in
  the pool's real use, so a pool's free capacity is `total - max(booked, used)`. A volume with
  neither a quota nor a measured use makes the pool's booked and free capacity unknown, and it is
  named as the reason (`domains/cluster/capacity.py`).
- **Capacity is booked against the pool, not `/`**. CPU may be overcommitted by a stated factor,
  with `limits.cpu.allowance` for fairness. Memory and disk may not be overcommitted beyond
  stated factors. In OSaaS, a host booked 500 GB onto a 100 GiB pool (2026-10-01).

## Later

OVN networks and shared storage would let a stack span members and move live. That is a separate
ADR with its own lab measurements, and nothing in the v1 manifest may assume it.
