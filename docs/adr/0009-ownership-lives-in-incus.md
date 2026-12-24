# ADR 0009

Every object corral creates carries its owner in Incus `user.corral.*` keys. corral never
touches an object without them.

## Context

OSaaS identifies its objects by name pattern (`_refuse_foreign_name`). Two incidents came from
names:

- with per-project names, a client's second instance took the same name as the first, "reused"
  the first instance's container, and rollback deleted it (OSaaS 2026-09-29);
- long names truncated to the same identifier merged two clients' databases.

## Decision

- Names are derived, never typed:
  - instances are `<stack>-<service>`, or `<stack>-<service>-a|b` for blue-green services;
  - volumes are `<stack>-<volume>`.

  A stack name is lowercase letters, digits and `-`, at most 30 characters. Underscores are
  refused.
- When a stack is created, **its whole derived name set is checked** against everything Incus
  holds, in every project. A collision is refused, not suffixed.
- Every instance and volume corral creates has these keys:
  - `user.corral.stack=<stack uuid>`
  - `user.corral.service=<name>` (instances) or `user.corral.volume=<name>` (volumes)
  - `user.corral.revision=<n>`, the revision it was created or last updated from
  - `user.corral.slot=a|b`, for blue-green services
- The temporary copy that verifies a backup has an id of its own in `user.corral.stack`, and the id
  of the stack it was made from in `user.corral.copy`. A call on the copy has to name both, so it can
  never reach the original. The copies' network and its ACL belong to no stack and have
  `user.corral.role=isolation` (ADR 0020, "As built: step 5").
- **Plan observes by key, not by name.**
  - An object with the right name but no keys, or another stack's keys, is a conflict. Plan
    refuses it and never adopts it.
  - An object with the keys and no stack is an orphan, reported by the drift sweep.
- **Every destructive call in the Incus client re-reads the object's keys** and refuses when
  they do not name the stack the operation is about. This guard lives in the client, the only
  place that calls Incus. It is checked against what the client reads, not what the planner
  assumed. In OSaaS, the guard's blind spot was testing names the agent computed instead of
  the ones the platform computed.
- **What makes the guard atomic, and what does not.** Incus honours `If-Match` on PATCH: it
  returns 412 when the ETag is stale. It ignores `If-Match` on DELETE: an instance and a volume
  were both deleted with a stale ETag (measured 2026-10-12, `lab/incus-api-probe.py`). So a
  config write is sent with the ETag of the read that checked the keys, and is atomic with it.
  A delete is a re-read immediately before the call. The window in between is covered by ADR
  0005's one operation per stack, not by Incus.

## Consequences

- Objects created by hand in the cluster stay safe from corral. corral shows them as unmanaged and
  counts them against capacity (ADR 0012, which replaces the earlier "invisible" rule).
- Adopting an existing instance into a stack is an explicit plan that writes the keys after
  showing what it will claim (ADR 0012).
