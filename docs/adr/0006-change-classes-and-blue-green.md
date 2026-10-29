# ADR 0006

Every manifest field has a change class, and `replace` follows each service's update strategy.

## Context

In OSaaS, which instance keys can change on a running container is a hand-kept list
(`RESIZABLE_CONFIG_KEYS`). Image changes go through a hardcoded blue-green rebuild, and
`raw.lxc` applies only after a restart. The operator learns which kind of change they made by
watching it happen.

## Decision

The schema annotates every field with one of four classes (`x-corral-change`):

| Class | Meaning | Examples |
| --- | --- | --- |
| `live` | Applied to the running instance | `resources.cpu`, `resources.memory`, routes, egress rules |
| `restart` | Needs the instance restarted | `env`, `security`, `raw.lxc`-backed limits |
| `replace` | Needs a new instance | `image`, the root disk, `user`/`command` for OCI images |
| `stack` | Not an instance change | `secrets`, `backups`, `placement` (which becomes a move, ADR 0008) |

The plan shows the class of each action. The panel shows, before apply, "this restarts *web*" or
"this replaces *db*".

`replace` follows the service's `update` strategy:

- `recreate`: stop, delete, create. There is downtime. The default for stateful services, whose
  data lives in volumes.
- `blue-green`: the new instance is created in the other slot (`-a`/`-b`), waits until ready,
  routes swap, and the old slot is deleted. **There is never a rename.** `incus rename` requires
  a stopped instance, and in OSaaS the "cosmetic" final rename caused an outage (OSaaS ADR 0009).
  The live slot is recorded on the stack and in an Incus label, never computed.
- A service with a writable volume cannot be `blue-green`, because two slots would share it. The
  schema refuses that combination.
- `in-place`: there is no replace. A plan that needs one is refused. This is for instances whose
  root disk holds state the manifest cannot rebuild, which adoption drafts this way (ADR 0012).
  `live` and `restart` changes still apply.

Rollback within an operation deletes only what *this* operation created. Before the swap, that is
the new slot; after the swap, nothing.
