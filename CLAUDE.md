# CLAUDE.md

Guidance for Claude Code when working in this repository.

corral manages one Incus cluster and the stacks on it, as described by manifests (`README.md`).
The decisions are in `docs/adr/`. What is left to build is in `PLAN.md`. The manifest format is
in `docs/manifest.md`. Where a rule comes from an OSaaS incident, the incident is in
`docs/inherited-lessons.md`.

Where this file and the code disagree, the code wins and this file is a bug. Say so.

## Status

Built so far:
- PLAN.md 1.1 (without `frontend/`), 1.2, 1.3, 1.4 and 1.7: the backend with Kerberos sign-in,
  the Incus client, the cluster domain, the `corral` CLI, `corral-setup` and the `.deb`;
- phase 2 except adoption: manifests, revisions, secrets, plan, apply and delete, run by
  `corral-worker` (ADR 0014);
- the panel, `frontend/` (Angular 21, served by `backend/panel.py` on the API's origin);
- the live monitor: one sampler of `/1.0/metrics` streamed to the panel (ADR 0016);
- direct management of any instance from the panel: state, console, metrics, terminal,
  snapshots, config and delete for unmanaged ones (ADR 0015);
- adding a member (PLAN 1.4.5): a join token and one checksummed command, from the panel
  (ADR 0001, "As built");
- new instances from the panel, as a one-service stack or standalone (unmanaged), and member
  edits, evacuate and restore, and each member's hardware (ADR 0017);
- the ingress (PLAN 4.1, 4.2 `internal`): one Caddy stack per member, with routes written as
  files that carry their owner (ADR 0007, "As built");
- more of Incus in the panel: warnings, live lifecycle events, the config-key schema, images,
  the trust store, instance logs, rename, move, copy, rebuild, backups, files, the snapshot
  schedule and the SPICE console (ADR 0015 and ADR 0016, "As built"). The required API
  extensions are a list (ADR 0002, "Versions"). What is not measured yet is in `lab/README.md`.
- GPUs and displays (ADR 0018): a service's `gpu`, checked against the member's cards and their
  holders before a plan or a standalone create; each GPU and its holders on the hardware page;
  `display` on a route, offered next to SPICE in the instance's screen menu; a container's `gpu`
  `gid` and `mode`, and a desktop in the browser (XFCE and KasmVNC) as a new-instance form option;
  each GPU's sensors in the live monitor, read through the member's ingress (ADR 0018, "As built:
  GPU sensors").
- deleting from the instance list: unmanaged instances, one or several; a stack's row opens its
  stack's delete plan (ADR 0015, "As built: delete from the list").
- the cluster map (`/map`): members, stacks, instances, routes and declared references, drawn from
  the inventory and the stacks' applied revisions (docs/design.md, "Mapa").
- the panel in Spanish and English, chosen per browser (ADR 0019).
- the remote image catalog: what images.linuxcontainers.org offers, searched and pulled from the
  Imágenes page (docs/design.md, "Imágenes"). Custom images are a plan with open decisions (PLAN.md).
- backup targets (ADR 0020, step 1): S3, FTPS and FTP behind `BackupTarget`, tested before they are
  stored, with the recovery key and the Copias page.
- backups by hand (ADR 0020, step 2): restic behind `BackupEngine`, a stack's marked volumes
  frozen, sent and read back, run by `corral-worker-long` on the `long` queue.
- restore (ADR 0020, step 3): a backup into the same stack or into another, as a plan with a
  volume map. The volumes are imported while the stack runs and swapped with its services
  stopped. The replaced ones are kept until a plan deletes them.
- scheduled backups (ADR 0020, step 4): `backups` in a manifest, kept by a clock in
  `corral-worker` (`domains/backups/clock.py`), with `pre` commands, retention, the weekly prune
  and the scheduled check.
- verification by restore (ADR 0020, step 5): the newest backup started as an isolated, temporary
  copy of the stack (`domains/backups/verify.py`), and a last backup before a stack is deleted
  (`domains/stacks/deletion.py`).

The measurements are in `lab/README.md`. The order of the remaining work for the first install is
the "First install" section of PLAN.md.

Development: `make install`, then `make dev-up` (PostgreSQL and Redis in Docker on this
workstation only, never on a member), then `make verify`. The panel needs Node 22 or later on
this workstation; `npm start` in `frontend/` proxies `/api` to a running corral
(`frontend/proxy.conf.mjs`). The machine needs MIT krb5 with its KDC
binaries (`krb5kdc`, `kadmin.local`, `krb5-config`): `gssapi` builds against it, and the Kerberos
tests start throwaway realms.

## Rules to hold before writing code

- **Only `backend/infrastructure/kerberos.py` imports `gssapi`** (ADR 0011). A failed GSS `step()`
  raises at the next look at the context, so every look is inside the `except`.
- **Only `backend/infrastructure/incus/` talks to Incus**, over its REST API with the cluster's
  client certificate. Never through the `incus` CLI and never through `subprocess` (ADR 0002). The
  project and the target are injected there, once.
- **Only `backend/infrastructure/restic.py` runs a process**, and only restic (ADR 0020). Its
  password goes in the environment and its data through a pipe, never in argv. It gets none of
  corral's own environment.
- **An archive from Incus is whole only when corral has seen its end.** Incus answers 200 before
  it reads the volume (ADR 0020). `domains/backups/archive.py` is the check.
- **A backup's copies carry `user.corral.backup`**, and its steps reach a volume only through an
  owner that names the backup. A plan does not count them as the stack's volumes.
- **An archive sent to Incus ends only when corral has checked it.** Incus extracts a body cut at
  a file boundary as if it were whole (ADR 0020). `domains/backups/rewrite.py` holds the
  archive's last blocks until the bytes read are the ones the backup stored.
- **A restore's volumes carry `user.corral.restore` or `user.corral.replaced`**, and its steps
  reach one only through an owner that names the restore. An apply plan is refused while a volume
  carries the first, and counts neither as the stack's.
- **A stack's temporary copy carries its own id and `user.corral.copy`**, and its steps reach it
  only through an owner that names both. Every direct write to one is refused (ADR 0020).
- **No service of a copy starts until the canary has answered**, and an answer that is not
  understood stops the copy. Incus shows a network's rules even when none is in force (ADR 0020).
- **Every instance of a copy is ephemeral**, so that a member that is restored after an evacuation
  cannot start one (ADR 0020).
- **Nothing is deleted under a running import**, and an import that ended well counts only once
  its volume is read (ADR 0020).
- **Every destructive Incus call re-reads the object's `user.corral.*` keys** and refuses when
  they do not name the stack being operated on (ADR 0009).
- **Names are derived, never typed**, and a new stack's whole derived name set is checked
  across every project.
- **Objects without `user.corral.*` keys are unmanaged.** corral shows them and counts their
  capacity. It writes to an unmanaged instance only through the `UNMANAGED` guard, which refuses
  any instance a stack owns, and records each write (ADR 0015). A standalone instance is created
  through the same guard, with no `user.corral.*` key (ADR 0017). A stack's config and existence
  stay with its manifest.
- **Setup never destroys.** It detects, proposes and confirms. It never deletes, renames or
  reformats an object, database or disk that already exists (ADR 0010).
- **No domain, port or address is fixed in code.** The cluster's domain, ingress ports and panel
  name are settings (ADR 0007, ADR 0013). Examples use `${cluster.domain}`.
- **root never signs in**, and no role map can grant it access. Passwords travel only in HTTPS
  request bodies (ADR 0011).
- **The manifest's JSON Schema is the single source** for validation, change classes and the
  panel's types (ADR 0004, ADR 0006).
- **Plan, then apply.** Apply takes a plan id whose hash must still match. The drift sweep plans
  and stores the result, but never applies it (ADR 0005).
- **Operations**:
  - one dispatcher sets a step to RUNNING and records the Incus operation it waits for;
  - every action type has its own timeout;
  - a timed-out step never authorises a delete or a rollback;
  - a recorded Incus operation that returns 404 is unknown, never failed (it is gone 5 to 8 s
    after finishing);
  - a skipped step means the operation is not `completed`;
  - steps converge, so a retry reaches the same state;
  - a generated secret is read, never regenerated.
- **Unknown is not zero.** Any measurement or probe that could not be read shows as unknown, and a
  plan built on an unknown is refused.
- **Secrets travel in request bodies**, never in argv, URLs or logs. Errors that are broadcast
  are redacted.
- **One web worker** for Socket.IO, with a Redis message queue.
- **Long work is never on the `operations` queue.** It goes on `long`, which has its own worker.
  Which job and queue run an operation kind is one table, `domains/operations/runner.py`.
- **Whether an operation is being run is its Redis lock's to say** (30 s, renewed), never RQ's
  job status (ADR 0014).
- **The panel has no inline script or style**: no component `styles`, no `style="..."`, and
  every class a design token (`make check-frontend-styles`). Its CSP is in `backend/panel.py`.
  The terminal page (`frontend/public/terminal/`) and the console page (`frontend/public/vga/`)
  are separate documents, and they alone allow inline styles, because xterm.js and spice-html5
  write them.
- **Every word the panel shows is a message** in `frontend/src/app/core/i18n/messages/`, in `es`
  and `en`; templates read `t().area.key` (`make check-frontend-text`). Backend and Incus text is
  shown as sent (ADR 0019).
- **A route file names its owning stack in its first line**, and a step reads it back before it
  overwrites or removes the file (ADR 0007). Caddy's admin API is never called by corral.
- **Instances get no profile.** Their devices come from the cluster's stack pool and network and
  from the manifest (ADR 0014).
- **Modular by design.** What can vary (a backup target, a DNS provider, where a probe runs) is an
  interface with one adapter per kind, chosen in one place; the domain never branches on the kind.
  Domain code depends on the interface, and I/O stays in `infrastructure/`. Each module has one
  reason to change. Add an interface when a second kind exists or is planned, not before.

## Verifying a change

- `make verify` must pass before a commit. It starts the dev services itself.
- New source files must be `git add`ed before `make verify` passes (`make check-tracked-sources`).
- Every guard needs a negative control: break the thing on purpose and watch the test fail.
- `make test-lab` runs the Incus client against the lab member (`lab/README.md`). Run it
  after changing `backend/infrastructure/incus/`.
- Prefer measuring on the lab cluster to reasoning about Incus. Several OSaaS rules exist because
  the measurement disagreed with the reasoning.
