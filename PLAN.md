# PLAN

What is left to build, in order. Each phase ends with something an operator can use, measured
on the lab cluster (phase 0) and not just tested.

## First install: one member, LAN only

The shortest path to corral installed on the LAN server: it manages a cluster of one, creates and
deletes stacks from manifests through the CLI, and publishes their routes on the LAN. It runs
these items in this order, and the rest of the plan keeps its numbering for later.

1. Phase 0: 0.1, 0.4, 0.6, 0.7, 0.9 and 0.10, in a single VM. Not on the server itself: 0.9 is
   the measurement that decides whether setup may touch a host that is already in use.
2. Phase 1: 1.1 (without `frontend/`), 1.2 (the panel form waits for the panel; CLI and
   SPNEGO come first), 1.3, 1.4 and 1.7.
3. Phase 2: 2.1 to 2.4, plus the CLI part of 2.5. The backup before a delete came later, with
   ADR 0020, step 5.
4. Phase 4: 4.1 and 4.2 in mode `internal`, on the default ingress ports 9080 and 9443.
5. Phase 3: 3.1 and 3.2 (`recreate` only).
6. Phase 2.6 (adoption), once plan and apply are trusted on new stacks. Adopt the LAN `dns`
   instance (`update: in-place`), then 4.3 with provider `dnsmasq` and 4.4. Until then the DNS
   provider is `manual`.

Status, 2026-10-12: items 1 and 2 are done, and corral is installed on the LAN server from the
`.deb` with `corral-setup`. It has a loop pool for stacks, a KDC, and the admin signs in. Its five
existing containers show as unmanaged and were not touched. DNS records are deferred (ADR 0013).

Status, 2026-10-13: items 3 and 4 are built and measured on the lab (phase 2 and phase 4
below). The LAN server runs phase 2 and the panel. Next is item 5, phase 3.

Nothing on the server has backups until phase 6. Before any real data goes there, move a
minimal 6.1 (export volumes to a target) ahead of item 5.

## 0. Lab and measurements (before any code)

Three QEMU VMs (Ubuntu 26.04, Incus at the same version, btrfs pool on a real disk, not a
loop file). OSaaS's QEMU lab is the starting point.

1. Bootstrap a cluster by hand from a preseed, then join the second and third members with tokens.
   Record the exact preseed, including `member_config` for the pool.
2. **Quorum.** With two members, stop the bootstrap node: does the API answer from the other
   member? Repeat with three. Record `cluster.max_voters` and the roles each member gets
   (ADR 0001).
3. **Upgrade.** Upgrade one member's Incus and measure how long the API is unavailable until
   the others match.
4. An OCI image (`docker.io/library/postgres:16`) through an `oci` remote, with `?target=`. Does
   every member pull it, or does the image move between members?
5. `/1.0/metrics` on one member: does it cover every member, or does it need `?target=` for each?
6. Volume usage on btrfs: `GET .../volumes/custom/<v>/state` against `du` inside the instance.
7. `/1.0/operations/<id>/wait` after the waiting client disconnects and reconnects: can a new
   process find the operation and its result? (This is what ADR 0002's "the step records the
   Incus operation" depends on.)
8. Copying an instance and its custom volume between members (the move in ADR 0008): how long
   per GB, and what is left behind if the copy is interrupted.
9. `cluster enable` on a standalone server that already has running instances (ADR 0010): do the
   instances keep running, does the server certificate change, and what happens to
   `core.https_address`?
10. Renaming a stopped instance, and a custom volume attached to it (ADR 0012): what has to be
    detached first, and how long the instance is down.

Write each result into the ADR it confirms or changes.

Done on 2026-10-12: 0.1, 0.4 (one member), 0.6, 0.7, 0.9 and 0.10, plus what a restricted
certificate can do. The results are in `lab/README.md`. 0.2, 0.3, 0.5, 0.8 and 0.4's
multi-member question need more members.

## 1. Skeleton and cluster

1. Repository layout lifted from OSaaS: `backend/` (Flask, domains, infrastructure), `frontend/`
   (Angular, `shared/ui`, design tokens), `cli/`, `packaging/`, and `make verify` with the
   checks that apply (migrations vs models, frontend types vs backend, WebSocket events,
   documented settings, design tokens, spec references).
   Done on 2026-10-12: `backend/`, `cli/`, `setup/`, and `packaging/`. `make deb` builds one
   `.deb` with a pinned CPython 3.11, gunicorn with one worker and TLS. `make verify` runs lint,
   tests, and checks for spec references, settings, migrations, tracked sources, and the Incus
   and Kerberos boundaries, each with a negative control.
   On 2026-10-13, `frontend/` was added (Angular 21, served by the API's own process under a
   CSP without inline script or style). Its checks are generated manifest types and design
   tokens with no component CSS. The WebSocket events check comes with PLAN 5.1.
2. Auth (ADR 0011): an authenticator registered in `shared/auth.py` (the seam 1.4 left: with none
   registered, every endpoint answers 401). Kerberos principals mapped to roles (`viewer`, `operator`, `admin`). The panel
   form is checked against the KDC and verified with the keytab, then a session cookie with CSRF.
   The CLI uses SPNEGO. Bearer tokens are for machines only. `root` is refused before roles are
   looked up, with a negative-control test.
   Done on 2026-10-12:
   - the form is verified with the keytab, with a forged-KDC negative control;
   - SPNEGO with mutual authentication;
   - Redis sessions with CSRF and Origin;
   - failed sign-ins throttled;
   - the role map, with a last-admin guard and `flask roles` for the first admin;
   - expiring machine tokens;
   - `corral whoami` and `corral cluster ...`.

   It is tested against throwaway KDCs in `make verify`. The KDC that setup creates or finds is
   PLAN 1.7.
3. `infrastructure/incus/`: the REST client (ADR 0002), with project and target injected in one
   place, operations awaited with a timeout, and the ownership guard on every destructive call
   (ADR 0009). It is tested against a recorded fixture and against the lab.
   Done on 2026-10-12. The client has validated scopes, a pinned certificate, and failover only
   when nothing was sent. It covers instances and custom volumes, and `wait` outcomes (including
   timed out and vanished). The guard runs on deletes, state changes and config writes. It has
   fixture tests with negative controls, plus `make test-lab`. Pools, members and images come with
   1.4 and phase 2, when they are needed.
4. Cluster domain: register a cluster (address list and client certificate), list members and
   their roles, show quorum, and show pools with booked against real capacity. Inventory every
   project's instances and volumes, and show the ones without keys as unmanaged, counted in
   booked capacity (ADR 0012). Grow a pool from the panel, never shrink it, and refuse a grow
   that the backing filesystem's free space does not cover (ADR 0010).
   Done on 2026-10-12, as API and domain (`/api/v1/cluster/...`):
   - register the cluster, with the server certificate pinned after a fingerprint probe and the
     client key encrypted;
   - members and quorum;
   - booked against real capacity per pool and member, with unknown volumes named;
   - every project's instances and volumes, with the unmanaged ones marked;
   - the pool backing, and growing a loop-backed pool.

   It is checked against the lab with `make test-lab`, and read-only against the LAN server.
   Every endpoint needs a role, and until 1.2 none is reachable (`shared/auth.py`). The CLI and
   panel views come with 1.2 and 2.5.
5. Add a member: create a join token, then show a one-time install command (checksummed script,
   refused over HTTP, failing on an empty download). Watch the member come online.
   Done on 2026-10-13 (ADR 0001, "As built"): the panel's Nodes page, `/api/v1/cluster/join`, and
   `join.sh`. A bare lab VM joined in 62 s. Not done: recording the new member's `PoolBacking`,
   and a CLI command.
6. Remove a member: refused while stacks live on it.
7. `corral setup` (ADR 0010, ADR 0011, ADR 0013): ask for `cluster.domain`; choose a mode (`co-located` or `control`); check, install or
   reuse Incus, the pool, the network, PostgreSQL and Redis; find a realm or create an MIT KDC;
   create the first admin as a native user; write the keytab and the panel certificate; and offer
   the opt-in root hardening. It is tested with `apt install` on a bare VM and on a VM that
   already runs instances, and a rerun on either one must change nothing.
   Built on 2026-10-12, co-located mode only (ADR 0010, "As built"). On a bare VM: installed,
   signed in three ways (`lab/check-sign-in.sh`), and a rerun changed nothing. `control` mode,
   joining an existing realm, and a disk pool on real hardware are still to do.

## 2. Manifests: create and delete

1. `schema/stack.v1.json` with `x-corral-change` on every field, plus generated TypeScript
   types and a `make verify` check that they are fresh.
2. `Stack` and `StackRevision`, validation (schema, references, derived names checked across every
   project), and secrets (generated and provided, encrypted).
3. Plan for a new stack: create volumes, then instances, then probes. Apply: an `Operation` with
   steps on RQ, with a single dispatcher (ADR 0005).
4. Delete: backup, verify, then destroy, for stacks with backups. Names are released only when
   nothing is left.
5. Panel: a stack list, a stack page (services, status, revisions), and a YAML editor with schema
   hints. CLI: `corral validate`, `corral plan`, `corral apply`.
6. Adoption (ADR 0012): draft a manifest from unmanaged objects, with env values as `provided`
   secrets, and plan the key writes plus any renames, shown as downtime. After the apply, the
   stack's next plan must be empty.

Done on 2026-10-13: 2.1 to 2.4, and the CLI part of 2.5 (ADR 0014):
- the schema with a class on every field, checked by `make check-manifest-schema`;
- revisions, generated and provided secrets, plans with a hash, and operations on RQ;
- a plan that creates, resumes an interrupted create, and deletes;
- in the CLI, `corral validate`, `plan`, `apply`, `operation`, `stacks` and `secret set`.

Measured on the lab with `lab/check-stacks.sh`: the apply, a worker SIGKILLed mid-step and
resumed, and a delete that leaves nothing.

On 2026-10-13, also the panel part of 2.5 and 2.1's generated TypeScript types. The panel has:
- a stack list;
- a stack page with its secrets, revisions and last operation;
- a YAML editor that validates against the schema;
- plan and operation pages, the operation followed until it settles.

It was exercised in a browser against the lab, from creation to deletion. The editor is a plain
textarea: schema hints as you type come later.

2.4's backup before delete was built on 2026-12-23 (ADR 0020, step 5). Still to do: 2.6.

## Direct instance management (ADR 0015)

Done on 2026-10-13, at the operator's request, ahead of phase 3. Any instance can be started,
stopped, restarted, snapshotted and restored, with its console, metrics and a terminal; an
unmanaged one can also be reconfigured and deleted. Every action is recorded. Measured on the lab
with `lab/check-instances.sh`.

## New instances and members (ADR 0017)

Done on 2026-10-13, at the operator's request. "Nueva instancia" writes a one-service manifest or
creates a standalone unmanaged instance. A member's description, failure domain, groups, settable
roles and scheduling can be edited, and the member evacuated (stop only, while it holds a stack)
and restored. Each member's hardware is shown. Member evacuation as a reviewed list of moves is
still 6.3.

## GPUs and displays (ADR 0018)

At the operator's request, 2026-10-13, ahead of phase 3.

1. The manifest's `gpu` field, rendered to the device `gpu`, in stacks and standalone instances.
2. The plan's GPU check against the member's `/1.0/resources` and every instance on the member,
   with the holders in the plan's hash.
3. The hardware page's GPUs, with what each offers and who holds it; the new-instance form picks
   one from there.
4. `display` on a route, and the instance's screen menu: SPICE for a VM, plus each display
   route of its service.
5. On the lab: a VM with `native-context`, a container with `physical` and VA-API, and KasmVNC
   behind a route, each measured and written into ADR 0018.
6. Later: a TURN stack for WebRTC displays, and setup detecting the IOMMU and vfio.
7. Each GPU's sensors in the live monitor, read through the member's ingress (ADR 0018, "As
   built: GPU sensors"). Later: use per instance from each client's `fdinfo`.

Done on 2026-10-13: 1 to 4. 5 needs a lab member with a GPU. 7 on 2026-10-29.

## 3. Updates

1. Plan for an existing stack: a diff by change class (ADR 0006), and the stored plan hash
   checked on apply.
2. `live`, `restart` and `replace` with `recreate`.
3. `replace` with `blue-green`: slots, the ready gate, route swap and slot deletion. Rollback
   only before the swap.
4. Revision history and "apply revision N" from the panel.

## 4. Ingress and DNS

1. The `system-ingress` stack per member (ADR 0007): one Caddyfile per hostname, then validate,
   then reload.
2. TLS mode per cluster (`internal`, `caddy`, `edge`, `tunnel`), stated and never inferred.
3. DNS providers (ADR 0013): `manual`, `dnsmasq` (hostsdir files for records; conf-dir files plus
   `--test` and a restart for SRV records and wildcards) and `cloudflare`. A route's record is
   updated by moves.
4. The panel's DNS page: derived, static and foreign records. Edits are small plans. Changing
   `cluster.domain` is a plan that covers records, the keytab, the panel certificate and routes.

Done on 2026-10-13: 4.1, and 4.2 in mode `internal` (ADR 0007, "As built"):
- the ingress is enabled per member, with a pinned address for its `nat=true` proxies;
- each route is a file with its owner's header, validated, reloaded and then checked from
  corral's host;
- the ingress CA's root can be downloaded from the panel.

Measured on the lab with `lab/check-ingress.sh`. The modes `caddy`, `edge` and `tunnel` are still
to do.

## 5. Observation

1. Live progress over Socket.IO (operators room, step events).
2. A metrics sweep from `/1.0/metrics`, with booked against used capacity per member and pool.
   "Could not read" shows as unknown.
3. A drift sweep: plan every stack and store non-empty plans, plus orphans by `user.corral.*`
   key (ADR 0005, ADR 0009).
4. `live` probes and their history. They never restart anything.
5. The external watchdog (lifted from OSaaS `watchdog/`) on a machine outside the cluster.

Done on 2026-10-13, ahead of the rest of phase 5, at the operator's request: the live part of
5.2 (ADR 0016). It is a monitor per member and per instance, sampled every 2 s and streamed to
the panel, with ten minutes kept in memory. Still to do in 5.2: storing samples, and the
booked-against-used view over time.

## 6. Backups, moves and templates

Next after the fixes of 2026-12-23, ahead of phase 3 (decided 2026-12-23). corral is a stack
manager first, so backups start from what a stack declares.

1. Backups as declared, incremental, with restic: ADR 0020 has the design and the build order.
   Its five steps are built: S3, FTPS and FTP targets, the recovery key, a backup taken by hand and
   read back, its restore, the schedule with `pre` commands, retention and the weekly prune, and
   verification in an isolated copy with a last backup before a delete. A stack with a GPU cannot
   be verified that way.
2. Restore into a stack through an explicit volume map (ADR 0020). Built on 2026-12-23, into the
   same stack and into another. Swapping a replaced volume back is not built.
3. Moving a stack between members (ADR 0008), and member evacuation as a reviewed list of moves.
4. Templates: parametrised manifests that render into a stack. Odoo becomes one of them.

## Custom images (to be defined)

Asked for on 2026-11-04, as a plan only: several decisions are the operator's before any code.
Done so far is the remote catalog on the Imágenes page (docs/design.md, "Imágenes"); a custom
image would be a third tab there, and a third form of a service's `image`.

What Incus gives, all through the REST API (ADR 0002):
- `POST /1.0/images` with `source.type: instance` or `snapshot`: publish a stopped instance, or
  one of its snapshots, as an image in a project, with aliases and free-form `properties`;
- the same endpoint with a tarball in the body: an image built elsewhere (distrobuilder);
- `PUT /1.0/images/<fp>` and `/1.0/images/aliases`: properties, `expires_at`, an alias moved to a
  new build;
- a cluster copies an image to the member that needs it (`cluster.images_minimal_replica`).

A first shape, to confirm or change:
1. A recipe is a document like a manifest, `kind: Image` (corral/v1), stored with revisions: a
   base (`images:debian/13` or another recipe), the type, the architecture, and the steps (files,
   packages, commands, cloud-init), validated by its own schema (ADR 0004).
2. A build launches a builder instance from the base, runs the steps, stops it, publishes it with
   the properties `user.corral.recipe` and `user.corral.build`, and deletes the builder. A build is
   long work, so it runs on its own queue, never on `operations`, and every step is recorded.
3. The image is ready only after a check: an instance from it boots and passes the recipe's probe.
   Only then does the alias `corral/<recipe>` move to it.
4. A manifest names it as `image: {local: <recipe>}` and the plan pins the build's fingerprint, so
   a new build is a `replace` the next plan shows, never a silent change.
5. Retention keeps the last N builds and any build an applied revision pins. Deleting one re-reads
   its `user.corral.recipe` first (ADR 0009).

To decide:
- **How it is built**: from a builder instance (above), with distrobuilder, by uploading a
  tarball, or more than one of these.
- **Where a recipe lives**: its own kind with its own page, or a section of the stack manifest that
  uses it.
- **Containers, VMs or both.** A VM build publishes a disk; its first boot and its agent need to be
  measured on the lab.
- **What a stack follows**: a pinned build (above) or the alias's newest build, and whether the
  drift sweep reports a newer build as drift.
- **When it rebuilds**: by hand only, on a schedule, or when its base has a new build in the
  catalog.
- **Which project holds the images**: each stack's project, or one shared project
  (`features.images=false` on the others).
- **Secrets and network during a build.** A secret must never end up in the image; whether a build
  may reach the internet, and through which ACL.
- **OCI**: building from a Dockerfile, and a registry stack in the cluster, or left out.
- **Sharing**: whether the cluster serves its images to other Incus servers (`public`), or not.

## Not planned

- Multi-tenancy, a client portal and billing (ADR 0003).
- OVN, shared storage and live migration (ADR 0008, "Later").
- Automatic repair of drift or automatic restart on a failing probe (ADR 0005).
