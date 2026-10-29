# ADR 0015

The panel manages every instance directly, unmanaged ones included. Every direct action is
recorded, and what a stack's manifest decides stays with the manifest.

## Context

ADR 0012 made unmanaged objects read-only: shown and counted, written only through an adoption
plan. In use, the operator wants corral to be the one place they run Incus from. That means
starting, stopping and restarting any instance, reading its console, opening a shell in it,
watching its metrics, taking and restoring snapshots, and changing or deleting the instances
they made by hand (decided 2026-10-13). Adoption stays the way to bring an instance into a stack.

## Decision

- **Two kinds of target, each with its own guard.** The Incus client takes either an `Owner`
  (a stack, ADR 0009) or `UNMANAGED`, and re-reads the instance before every write:
  - with an `Owner`, the instance's `user.corral.stack` must name that stack;
  - with `UNMANAGED`, the instance must have no `user.corral.stack` at all.

  A direct action on an unmanaged instance can never reach a stack's instance by mistake, and a
  stack's operation can never reach an unmanaged one.
- **What each kind allows directly:**

  | Action | Unmanaged | A stack's instance |
  | --- | --- | --- |
  | start, stop, restart | yes | yes |
  | console log, metrics | yes | yes |
  | terminal (shell) | yes | yes |
  | snapshots: take, delete | yes | yes |
  | snapshot restore | yes | yes, and the stack then shows as drifted |
  | change config | yes | no: edit the manifest |
  | delete | yes | no: a delete plan (ADR 0005) |

  A stack's config and existence are the manifest's. A direct change would be undone or refused
  by the next plan, so it is not offered.
- **Roles.** Viewers read state, the console log, metrics and snapshots. Operators start, stop,
  restart and take or delete snapshots. Admins change config, restore snapshots, delete, and
  open terminals. A terminal is a root shell inside the container.
- **Destructive actions need the instance's name typed back.** The API refuses a delete or a
  snapshot restore whose body does not carry `confirm: <instance name>`, so a script cannot
  delete by accident either.
- **Every direct action is recorded** (`instance_action`): who did it, which instance, what, and
  how it ended. A terminal's opening and closing are recorded. Its keystrokes are not.
- **Direct actions run in the request**, bounded by a timeout, because they are single Incus
  operations of a few seconds. They are not stack operations (ADR 0005), and they hold no
  stack's lock. The outcome is the operation's `metadata.status`. A timed-out wait is reported as
  unknown, never as done (ADR 0002).
- **The terminal** is an interactive exec (`wait-for-websocket`). corral's API proxies the
  browser's websocket to Incus's, with corral's client certificate. The browser authenticates
  with the session cookie, and the handshake's `Origin` must be the panel's own. The terminal page
  is a separate document with its own policy. xterm.js writes inline styles, so that page alone
  allows `style-src 'unsafe-inline'`. The panel keeps its strict policy (`backend/panel.py`).

## Consequences

- ADR 0012's "unmanaged objects are read-only" no longer holds. Inventory, the unmanaged count
  in capacity, and adoption stay as they were.
- CLAUDE.md's rule "never writes to them, except through an adoption plan" becomes "writes to
  them only through the `UNMANAGED` guard, and records each write".
- Deleting an unmanaged instance is now one admin action away. The typed name and the record
  are the only brakes, by the operator's choice.

## As built (2026-10-13)

- `/api/v1/instances/<project>/<name>` and its `state`, `config`, `delete`, `snapshots`,
  `console`, `history` and `terminal` routes; the panel's instance page, linked from the
  inventory; the terminal page at `/terminal/?project=…&name=…`.
- A config change is a PUT of the whole instance, so it can unset keys. It sends the `volatile.*`
  keys back as it read them: Incus refuses a PUT that leaves them out (measured). `image.*`,
  `volatile.*` and `user.corral.*` cannot be set or unset by hand. `environment.*` values are
  never shown and are masked in the record.
- The terminal ends when Incus sends an empty frame on the data stream, which is what it sends
  when the shell exits, though it leaves the stream open. The exec's operation is the backstop.
  gunicorn serves terminals on its threads (16), and two terminals plus API requests ran
  together (`lab/check-instances.sh`).

## As built: more of Incus (2026-10-13)

The panel reaches more of the 7.5.1 API, each one through the same target, guard and record:

| Action | Role | Unmanaged only | Notes |
| --- | --- | --- | --- |
| Instance logs (`lxc.log`, `qemu.log`) | viewer | no | `*.log` only: a generated config carries `environment.*` values |
| Rename, move to a member, rebuild | admin | yes | Incus does each only on a stopped instance; rebuild asks for the name typed back |
| Copy | admin | yes | The client copies only an unmanaged source: a copy keeps its source's keys (ADR 0009) |
| Backups: create, delete | operator | no | Kept on the member until they expire (1 h to 30 days) |
| A backup's download | admin | no | `backup.yaml` holds the whole config, secrets included |
| Files: browse, download | admin | no | A stack's files can hold its secrets |
| Files: upload (64 MiB), delete | admin | yes | A stack's files are declared in its manifest |
| Graphical console (SPICE) | admin | no | Running VMs; `frontend/public/vga/`, its own document like the terminal |
| Snapshot schedule | admin | yes | A form over the config keys `snapshots.*` |
| Devices: add, replace, remove | admin | yes | The instance's own devices, not its profiles'; never `root` or `eth0` (ADR 0014) |

- **One console per admin and VM.** SPICE opens a connection per channel. Incus serves them as
  its CLI does: one `vga` console operation held by its control stream, and a websocket to its
  data stream per channel. corral keys that session by who and which instance (no token in a
  URL) and ends it with its last channel.
- The browser asks for the websocket subprotocol `binary` (spice-html5), and the server names it
  only when asked (`infrastructure/websocket.py`).
- The client for the console is spice-html5 0.2.1 (LGPL-3.0, last published 2022), served
  unmodified with its licence from `/vga/spice/`.

## As built: delete from the list (2026-10-29)

- **The instance list deletes**: an admin checks unmanaged rows and deletes them in one dialog,
  confirmed by typing `eliminar N` (or the name, for one). Each is the same `delete` action,
  one after the other, recorded as before, and a failure stays in the dialog to retry.
- **A stack's row offers its stack's delete plan**, to an operator. The instance is not deleted
  by itself: the next plan would create it again, and a stack's existence is its manifest's.
