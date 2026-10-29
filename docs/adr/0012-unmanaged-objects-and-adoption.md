# ADR 0012

> **Amended by ADR 0015 (2026-10-13):** unmanaged instances are no longer read-only. The panel
> starts, stops, reconfigures, snapshots and deletes them directly, and records each action.
> Inventory, capacity and adoption below still hold.

corral shows what already runs in the cluster as unmanaged, never changes it, and brings it into a
stack only through an explicit adoption plan.

## Context

corral is installed on hosts that are already in use (ADR 0010). ADR 0009 made objects without
`user.corral.*` keys invisible to corral, and put adoption outside v1. On a host that is already
in use, that hides the services the operator cares about most, and it also hides the capacity they
take up.

## Decision

- **Inventory.** The cluster view lists every instance, custom volume and project in every project,
  with its member, status, limits and usage. An object without `user.corral.*` keys is shown as
  **unmanaged**.
- **Unmanaged objects are read-only.** ADR 0009's guard already refuses any destructive call on an
  object whose keys do not name the stack. There is also no non-destructive write path to them
  outside adoption: no start, stop, config or file write.
- **Capacity counts them.** Booked capacity on a pool (ADR 0008) includes every unmanaged
  volume's quota. Where a volume has no quota, its measured usage counts instead. Where neither
  can be read, the pool's free capacity is unknown, and plans that book on that pool are refused
  (ADR 0005).
- **Name collisions still refuse.** An unmanaged object holding a name that a new stack would
  derive is a conflict (ADR 0009). It is never reused, and the stack is never created around it.
- **Adoption** is a plan like any other, and it is applied by id:
  1. The operator picks unmanaged instances and volumes, and names the stack and its services.
  2. corral drafts a manifest from what Incus reports: image, limits, mounts, devices and env.
     **Every `environment.*` value is drafted as a `provided` secret**, preloaded with its
     current value. The operator turns the ones that are not secret into plain values while
     reviewing the draft. Nothing is copied into a manifest without being shown first.
  3. The plan lists one step per object: write its `user.corral.*` keys. Where the current name
     is not the derived name (`<stack>-<service>`, `<stack>-<volume>`), the plan adds a
     **rename, which needs the instance stopped**. The plan shows that as downtime.
  4. Applying the plan writes the keys and stores the draft as revision 1. From then on, the stack
     is managed like any other, and the next plan has to come out empty. If it does not, it shows
     what the draft got wrong.
- Some things cannot be read back. The draft marks those as unknown, and adoption is refused
  until the operator fills them in. An OCI instance's source can be read back: `image.id` keeps
  the reference (`library/postgres:16`, measured 2026-10-12).
- **An instance whose root disk holds state that the manifest cannot rebuild** (a system container
  set up by hand, host bind mounts, a GPU) is drafted with `update: in-place`. A change that would
  need a `replace` is then refused in the plan, instead of recreating the instance and wiping that
  state. The operator can change it to `recreate` only after moving the state onto declared volumes.

## Consequences

- This replaces ADR 0009's "invisible to corral" and "not part of v1". The guard and the naming
  rules in ADR 0009 are unchanged.
- The drift sweep reports keys with no stack as orphans, and objects with no keys as unmanaged.
  These are separate lists, and neither is acted on.
- Renames were measured on 2026-10-12 (PLAN 0.10). Both renames are refused while the instance
  runs. With the instance stopped, renaming a volume updates the device's `source` by itself, with
  no detach. The volume rename took 30 s even for a nearly empty volume, and the instance rename
  0.1 s. The plan estimates the downtime as about 1 s, plus 30 s per renamed volume, plus the
  service's `ready` time.
