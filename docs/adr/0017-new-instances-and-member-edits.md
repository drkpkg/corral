# ADR 0017

The panel creates instances outside a stack, and edits, evacuates and restores cluster members.
Both are direct actions, recorded like those of ADR 0015.

## Context

ADR 0015 let the panel act on any instance that exists, but corral still created only what a
stack owned. The operator wants one place to run Incus from. That means launching an instance
without writing a manifest, and changing a member's description, groups, roles and scheduling,
or taking it out of service, without the `incus` CLI (decided 2026-10-13).

## Decision

- **"Nueva instancia" offers two ways.**
  - *As a stack* (the default): the form writes a one-service manifest (service `app`, so the
    instance is `<stack>-app`) and opens it in the editor. From there it is a stack like any
    other: validated, stored as a revision, planned and applied (ADR 0004, ADR 0005).
  - *Standalone*: `POST /api/v1/instances` (admin) creates it now, through the `UNMANAGED`
    guard. It carries no `user.corral.*` key, so it is unmanaged from its first second, and
    every later action on it is ADR 0015's. Adoption (ADR 0012) can bring it into a stack.
- **A standalone instance is built like a stack's (ADR 0014).** No profile; `root` on the
  cluster's stack pool, always with a size; `eth0` on the stack network. Its `type`, `image`,
  `resources` and `incus` are the manifest's service fields, checked by the same schema, so the
  two ways share one vocabulary.
- **Advanced options are the manifest's `incus` field**, in both ways: raw config keys and
  devices, with the schema's refusals (corral's keys, `security.privileged`, the keys
  `resources` sets, `root`, `eth0`, `vol-*`). The form offers nesting (containers), Secure Boot
  (VMs), autostart and cloud-init `user-data` as fields, and completes other keys from Incus's
  own list, filtered by the `condition` Incus gives each key. Keys and devices that reach the
  host (`raw.*`, `security.idmap*`, `security.syscalls.*`, `linux.kernel_modules`, passthrough
  devices, a disk with a host path) are allowed with a warning; the schema is the rule, the
  warning is advice. As a stack, a `${` typed in a value is written `$${`, so it stays literal.
- **Its name is typed, and checked across every project.** It must not start with a digit. A name
  that a later stack would derive is caught by that stack's own check across projects.
- **A member's editable fields** are description, failure domain, groups, the roles Incus lets be
  set (`event-hub`, `ovn-chassis`) and `scheduler.instance` (`all`, `group`, `manual`). The
  database roles are Incus's: they are sent back as read and shown read-only. Every other
  `config` key is kept as read. The PUT carries the read's ETag (If-Match).
- **Evacuate needs the member's name typed back.** Its mode is `stop` (the default), `migrate` or
  `live-migrate`. A mode that moves instances is refused while the member holds a stack's
  instance: a stack lives on one member with its volumes (ADR 0008). Moving a stack is phase 6.
  Restore needs no confirmation.
- **Member changes are recorded** in `member_action` (who, which member, what, how it ended) and
  shown in Actividad with the instance actions and the stack operations.
- **Evacuate and restore run in the request**, waiting up to 90 s. A wait that ends first is
  reported as unknown, and the member's status says when it is done (ADR 0002).

## Consequences

- CLAUDE.md's "corral creates only what a stack owns" no longer holds. The client's
  `create_instance` takes `Owner | Unmanaged`, and still refuses `user.corral.*` keys from the
  caller.
- An evacuation stops a stack's instances, and its stack then shows as drifted, as after a
  manual stop (ADR 0015).
- The hardware page reads `/1.0/resources` of one member: CPU, memory, GPUs, NICs, disks with
  their partitions and the pools whose `source` names them, USB, system and load. Incus reports
  `rpm` 0 for a non-rotational disk and 1 for a rotational one of unknown speed. It measures no
  disk's use unless the disk backs a pool, so the page does not show one (measured on the LAN
  server, 2026-10-13).
