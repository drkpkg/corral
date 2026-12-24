# ADR 0002

Talk to the cluster's REST API with a thin client of our own; there is no host agent.

## Context

The OSaaS agent exists for three reasons:

- hosts are not reachable inbound;
- each host is its own Incus;
- host-level work (Caddy files, `du`, Docker's FORWARD rules) needs a process on the host.

In a native cluster, any member's API reaches every member (`?target=<member>`). Instances
are placed and moved by Incus, and per-instance metrics for the whole cluster come from
`/1.0/metrics`.

OSaaS's agent calls the `incus` CLI through `subprocess`. Secrets passed as
`--config environment.K=V` are visible in `ps` on the host. Argv must never be put in a message
(`agent/tests/test_no_raw_argv_in_messages.py`). Errors come back as text to parse.

## Decision

- corral talks to `https://<member>:8443` with a **client certificate** that the cluster trusts
  (`incus config trust add-certificate`). It keeps the list of every member's address and fails
  over between them.
- The client is **a thin module of our own over `httpx`** (`backend/infrastructure/incus/`), not
  `pylxd`, which follows LXD and whose API diverges from Incus. It has no CLI calls and no
  `subprocess`.
- The **project and target are injected in exactly one place**. In OSaaS, omitting `--project`
  silently used `default`. Here the client refuses a project-scoped request without a `Scope`,
  and refuses `project` or `target` passed any other way.
- **A Scope is validated when it is made.** Listing instances in a project that does not exist
  returns an empty list with 200, and asking for one instance there returns "Instance not found",
  the same answer as for an absent instance. An unknown target is ignored when listing instances,
  and refused when listing volumes (measured 2026-10-12). Without the check, a mistyped project
  would read as "nothing exists".
- **A custom volume's state is read on its own member.** Sent to another member, `?target=` is
  not followed for it: the member looks on itself and answers 404 (measured on gb, 2026-11-04).
  So the client sends a targeted volume state to the member's own `url`, and never fails over
  to another member for it.
- **The server certificate is pinned**, not checked by hostname. An Incus certificate names the
  host and loopback, not the addresses it is reached by. The client trusts exactly the
  certificate the cluster presents, and that certificate changes on `cluster enable` (ADR 0010).
- **Async Incus operations are awaited with a timeout per step**
  (`GET /1.0/operations/<id>/wait?timeout=`). The step records the Incus operation's uuid, so a
  restarted worker can find out what happened instead of guessing.
- **An operation's outcome is its `metadata.status`.** `wait?timeout=` answers HTTP 200 with a
  `Success` envelope even when the operation is still `Running` (measured 2026-10-12).
- **A recorded operation that returns 404 is unknown, not failed.** Incus forgets a finished
  operation after 5 to 8 s, and a restart of `incusd` drops a running one (measured 2026-10-12,
  PLAN 0.7). A worker that comes back later settles the step by observing the target object by its
  keys (ADR 0009). It never infers failure from the missing operation.
- **Files and commands inside instances use the API**: `POST /1.0/instances/<n>/files` and
  `/exec` with `record-output`. Secrets travel in request bodies, never in argv.
- **Nothing runs on the host outside Incus.** Anything that would need a host process becomes a
  system stack (the ingress, ADR 0007) or is dropped.

## Versions

Incus serves one API, `/1.0`, and it only grows: each addition is a named entry in
`api_extensions` (562 of them on 7.5.1). So corral has one client for every version, not an
adapter per version. It asks for capabilities by name and never compares version numbers
(distributions backport extensions into older version numbers).

- **The extensions corral needs are a list in the code**,
  `backend/infrastructure/incus/extensions.py`. Registration refuses a server that lacks any of them and names the missing ones. A feature that
  uses a new endpoint or field adds its extension there.
- **Readers are tolerant**: the client reads the fields it needs and ignores the rest, so a field
  a new release adds breaks nothing.
- **Raising the tested version** (ADR 0010) is a step of its own: record fixtures on the lab, run
  `make test-lab`, extend the list, and raise `NEWEST_TESTED` in
  `setup/corral_setup/incus_version.py`.

## Consequences

- No agent protocol, so OSaaS's ack and redelivery machinery (issue #68), the per-agent tokens and
  the `dispatched_server_id` checks have no counterpart. The step still records *which* Incus
  operation it is waiting for, and a report from any other operation is ignored.
- The client certificate is root on every member. It lives encrypted on disk, readable only by
  the `corral` user, and the runbook covers rotating it.
- **A `restricted` certificate is not read-only.** It limits projects, not verbs. A restricted
  certificate wrote to an instance, and it read its `environment.*` secrets (measured 2026-10-12).
  Read-only consumers such as the watchdog get a `metrics` certificate, which reads
  `/1.0/metrics` and gets 403 on everything else. corral's own certificate is the only client
  certificate in the trust store.
- `environment.*` values are stored in the Incus database and returned by any read of the
  instance. Secrets are safe there only because no client but corral can read instances.
- Docker must not be installed on members (OSaaS 2026-10-04: Docker's FORWARD DROP silently cut
  Incus bridges). The preflight check refuses a member that has it.
- If a future need really requires a host process, it gets its own ADR, and it reuses OSaaS's
  dial-out, ack-and-deadline design rather than inventing a new one.
