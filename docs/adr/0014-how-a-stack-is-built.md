# ADR 0014

How phase 2 builds a stack: each instance's devices are stated in full, probes run from corral's
host, one worker runs operations, and a worker that dies is replaced without losing the operation.

## Context

ADR 0004, 0005 and 0009 say what a plan and an apply are. They leave open several questions that
the first apply on the lab had to answer:

- where an instance's root disk and NIC come from;
- where a `tcp` or `http` probe runs;
- what happens to an operation whose worker dies while it waits on Incus;
- what a failed create leaves behind.

## Decision

- **No profiles.** An instance is created with `profiles: []`, and its devices are stated in full:
  - `root` on the cluster's stack pool, always with a `size` (ADR 0008);
  - `eth0` on the cluster's stack network;
  - one `vol-<volume>` disk per mount;
  - the manifest's `incus.devices`.

  A profile is shared state that an operator can edit by hand. The LAN server's `default` profile
  roots instances on a `dir` pool. A plan that silently picked that up would book the wrong pool.
- **The stack pool and the stack network are cluster settings** (`stack_pool`, `stack_network`).
  Setup records the pool it made and `incusbr0`. `PUT /api/v1/cluster/settings` (or
  `corral cluster settings`) changes them after checking them against Incus. A plan refuses
  without them, and refuses a network that is not a managed bridge.
- **A service's host name is `<instance>.<dns.domain>`.** `dns.domain` is read from the stack
  network, and is `incus` when the network does not set one. The plan renders it, so a domain
  change makes every plan that uses it stale.
- **`tcp` and `http` probes run on the instance's member**, to its IPv4 address on `eth0`. When
  corral's host is that member, they run from the host. Otherwise they run in the member's ingress
  instance, which is on the same bridge, through the Incus API (`domains/stacks/vantage.py`). A
  plan for another member with such a probe is refused until its ingress is enabled. This also
  covers `control` mode (ADR 0010). Every member's bridge can use the same subnet, so the address
  means nothing from another host: measured on 2026-12-23, a stack on `node02` was called ready
  because an unrelated instance on `node01` had its address and answered 200.
- **The probes of a temporary copy run from inside the instance**, through Incus's `port-forward`,
  because nothing outside its network reaches it (ADR 0020, "As built: step 5"). `vantage.py` picks
  one of the three places.
- A virtual machine's interface is not `eth0`, so corral finds its address by the NIC's MAC. Before
  2026-12-23 a `tcp` or `http` ready probe on a virtual machine never passed.
- **A check counts only once it has passed.** A ready probe or a route check whose last step did
  not succeed is planned again, even when nothing is left to build
  (`domains/operations/evidence.py`). Before 2026-12-23 the next plan left it out, and a stack that
  never passed became `active`.
- `exec` probes go through the Incus API. An exec that cannot run is `unknown`, never `fail`: a missing command is an
  operation `Failure` with "Command not found" and return 127, not an exit code from the
  service (measured 2026-10-13).
- **One worker, `corral-worker.service`, runs the `operations` queue.** It is an RQ
  `SimpleWorker`, so one job runs at a time, in the worker's process. ADR 0010 counted three
  workers. `long` and `system` come with the work that needs them (backups, sweeps).
- **An operation is held by a Redis lock that lives 30 s and is renewed every 10 s** while the
  worker that took it is alive. RQ's job status is not used to decide whether an operation is
  being run: a SIGKILLed worker leaves its job `started` in Redis until the job's timeout.
- **A dead worker's operation is resumed**:
  - by the restarted worker, 35 s after it starts, once the dead one's lock has expired;
  - or by hand, with `POST /api/v1/operations/<id>/resume` (`corral operation <id> --resume`).
    This is refused while a worker holds the lock.

  The resumed run starts again at the first step that has not succeeded. A step that recorded an
  Incus operation waits on that operation first. When the operation has vanished, the step
  settles by observing the object: an instance that exists with the stack's keys is "already
  there", and is not created again.
- **A failed create is not rolled back.** The objects it built stay, with the stack's keys. The
  stack is `failed`, and the next plan observes what exists and plans only what is missing.
  Deleting is a delete plan, read like any other. Nothing destructive happens without a plan
  (ADR 0005).
- **Secrets are rendered by the step**, just before the request that carries them. The plan holds
  `${secret:x}`, never the value, so neither a plan, its hash nor a stored step holds a secret.
  An error is redacted before it is stored.

## Consequences

- An operator who edits a profile changes nothing that corral runs. To change an instance's
  devices, they edit the manifest (`incus.devices`).
- A stack on the LAN server books its root disks on `corral`, not on the `dir` pool `default`.
- Restarting `corral-worker.service` during an apply delays it by up to 35 s and loses nothing.
  It was SIGKILLed in the lab during a cold image pull: the restarted worker resumed the
  operation, and the create Incus had finished on its own was observed, not repeated
  (`lab/README.md`).
