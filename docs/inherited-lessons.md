# Lessons inherited from OSaaS

OSaaS (`~/Projects/osaas`) learned these by running Odoo on Incus. Dates and issue numbers point
into its history. The longer record is its CLAUDE.md at commit `b804cfa1`
(`git show b804cfa1:CLAUDE.md`). **Bold** marks an outage, a data loss or a long hunt.

## Carried over as rules

| # | Rule in corral | Where | OSaaS origin |
| --- | --- | --- | --- |
| 1 | One dispatcher resets a step to RUNNING and records what it waits for | ADR 0005 | **Handlers that forgot made a step "complete" with the previous job's result, and the next step exec'd into a container that did not exist (2026-09-29)** |
| 2 | A report from any operation but the recorded one is ignored | ADR 0002 | A forged report could fake a backup verification |
| 3 | Per-action timeouts | ADR 0005 | **A global 300 s limit failed creates while they were still working; rollback deleted the result** |
| 4 | A timed-out step never authorises cleanup | ADR 0005 | **A lost "completed" became "failed", and rollback deleted a correct container (operation 85, 2026-08-02)** |
| 5 | Steps converge; generated secrets are never regenerated | ADR 0004, 0005 | **Re-provisioning rotated the DB password on every retry and locked the app out (2026-09-30)** |
| 6 | Settle status on success too; every operation names its target | ADR 0005 | Healthy instances stuck at `creating` |
| 7 | Long work on its own queues | ADR 0003 | A 40-minute backup stalled every create |
| 8 | One Socket.IO web worker plus a Redis message queue | ADR 0003 | **With 2 workers, 0 of 6 connections succeeded (2026-09-29)** |
| 9 | Drift is reported, never repaired; unknown is not zero | ADR 0005 | The reconciler's three states; "could not read" shown as 0 |
| 10 | Readiness is a real probe, not "start returned" | manifest `probes` | `incus start` returns as soon as init spawns |
| 11 | Exit 0 is not proof: verification restores and probes | manifest `backups.verify` | Builds boot their own artifact; backups are restored to verify |
| 12 | Derived names checked across every project; no underscores; no truncation | ADR 0009 | **A second instance "reused" the first's container and rollback deleted it (2026-09-29)**; truncated names merged two databases |
| 13 | Destructive calls refuse objects that are not ours | ADR 0009 | `_refuse_foreign_name`, and its blind spot |
| 14 | Secrets never in argv | ADR 0002 | `--config environment.*` visible in `ps` |
| 15 | Capacity booked against the pool, not `/` | ADR 0008 | **500 GB booked onto a 100 GiB pool (2026-10-01)** |
| 16 | Memory pressure (PSI), not peak usage, for any autoscaling | (future) | `usage_peak` was always 0, so the autoscaler never fired (2026-10-06) |
| 17 | Per-instance metrics from `/1.0/metrics` | PLAN 5.2 | One call, every project, about 2 ms per container |
| 18 | Caddy as one file per hostname, then validate and reload; never the admin API | ADR 0007 | **A `POST /load` deleted every custom domain on a host** |
| 19 | Reachability and TLS mode are stated, never inferred | ADR 0007 | 308 loops and 521s (2026-09-30, 2026-10-02) |
| 20 | No Docker on members | ADR 0002 | Docker's FORWARD DROP cut Incus bridges (2026-10-04) |
| 21 | Egress through allow-only Incus ACLs; tcp/25 denied by default | manifest `egress` | A `reject` beats any `allow`; shared bridge reached other tenants and the metadata address |
| 22 | Restore writes the target's volumes through an explicit map | manifest `backups` | **A dev restore nearly deleted production's volume (2026-10-04)** |
| 23 | Delete is backup, verify, destroy; names released only when nothing is left | ADR 0005 | **21 databases, 40 roles and 48 volumes left behind; a reused slug landed in an old database (2026-10-05)** |
| 24 | Blue-green slots, never a rename | ADR 0006 | **`incus rename` needs a stopped instance; the "cosmetic" rename was an outage (OSaaS ADR 0009)** |
| 25 | Watch from outside the cluster | ADR 0007 | Every Cloudflare incident answered 200 from inside (OSaaS ADR 0019) |
| 26 | Contracts generated from one source | ADR 0004 | OSaaS ADR 0013's cross-checks, made structural |
| 27 | Every guard has a negative control | CLAUDE.md | Six checks passed while measuring nothing |
| 28 | Stop workers before migrations | runbook (to write) | A worker waiting on Incus held a transaction, and `ALTER TABLE` stalled the app |
| 29 | Packaging: reproducible allowlisted tarballs, bundled CPython, env generated at install, `apt install` in tests, no backticks in heredocs | PLAN 1.1 | A `.coverage` leak, dash `curl \| tar` exiting 0, and executed backticks |

## Incus pitfalls to remember

- A request without a project silently acts on `default`.
- Project-scoped volumes cannot be shared across projects, and the setting cannot change while the
  project holds volumes.
- A new project with `features.profiles=true` has an empty default profile, and init fails with
  "No root device".
- A bridge network in a non-default project is refused.
- Instance status values are capitalised. (The CLI's `incus list <name>` matches by regex; the
  API does not have that problem.)
- `incus rename` requires a stopped instance.
- A volume attached as a device cannot be deleted, even when the instance is stopped.
- An image reference is split on its first colon.
- `raw.lxc` applies only on start, and multi-line values need `key=value`.
- `limits.cpu` given as a number spreads over every core. Use `limits.cpu.allowance` for fairness.
- A proxy with `nat=true` needs a static `eth0` address and a listen address the host really
  holds.
- `raw.mount.options` is not applied to custom volumes.
- A `dir` pool cannot snapshot. Loop-backed btrfs is slow under dpkg (use `force-unsafe-io`).
- A pool can grow online but never shrink.
- `/etc/resolv.conf` is a symlink in Debian images, and cannot be bind-mounted over.
- `/1.0/metrics` is cached for a few seconds.
- `state.memory.usage_peak` read 0 on Incus 7.5.1.
- A project that does not exist lists as empty (200), and its instances as "not found".
  `?target=` is ignored when listing instances. (Measured in corral's lab, 2026-10-12.)
- `If-Match` is honoured on PATCH (412) and ignored on DELETE.
- `wait?timeout=` returns a 200 `Success` envelope for an operation that is still running.
- A finished operation is gone 5 to 8 s later, and an `incusd` restart drops running ones.
- `incus storage create`, `incus storage volume create`, `incus launch` and `incus init` read
  YAML from a stdin that is not a terminal, and wait for its end: run them with `</dev/null`.
  It looked like random client hangs until it was found (2026-10-12).
- A proxy device with `nat=true` is unreachable from the same bridge unless `br_netfilter` is
  loaded; Incus logs it as a warning.
- A `restricted` certificate limits projects, not verbs: it can write, and it can read
  `environment.*`.

## Deliberately not carried over

- Everything Odoo-specific: `-i base`, neutralize, ports 8069/8072, filestore handling, the module
  catalog, and the code volume per `(version, revision)`. Odoo becomes a *template*
  (PLAN.md 6.4).
- Partners, row-level security, the portal and billing (ADR 0003).
- The host agent and its dial-out protocol (ADR 0002). If a host process is ever needed again,
  reuse that design instead of inventing one.
- The fixed prod/staging/dev triple and wake-on-visit. A stack is one environment; a team that
  wants three writes three stacks (or one template rendered three times).
