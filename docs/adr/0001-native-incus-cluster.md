# ADR 0001

Manage one native Incus cluster; a new server joins it as a member.

## Context

OSaaS runs Incus on every host independently. The control plane coordinates them, an agent on
each host dials out, and nothing moves between hosts except through S3 (OSaaS ADR 0005, OSaaS ADR 0010).
That design exists because OSaaS hosts can sit behind NAT and belong to different partners.

corral is for one team with servers it controls. The intent is "one master Incus server; any
server added later becomes part of the cluster."

## Decision

- corral manages exactly **one Incus cluster**. A single server is a cluster of one member.
- **Bootstrap.** The first server runs `incus admin init` with clustering enabled, from a preseed
  that corral renders (`lab/preseed-bootstrap.yaml`). `cluster.https_address` is always set to the
  member's real address. A preseed that fails validation leaves nothing behind (measured
  2026-10-12, PLAN 0.1).
- **Joining.** corral asks the cluster for a join token (`POST /1.0/cluster/members`). It then
  shows a one-time install command for the new server. That command installs Incus at the
  cluster's exact version, writes the preseed (`cluster_token`, plus `member_config` for every
  pool's member-specific `source`), and runs `incus admin init --preseed`. corral watches
  `/1.0/cluster/members` until the member reports `Online`.
- **Leaving.** Removing a member is an operation: evacuate (ADR 0008 decides what that means for
  local storage), then `DELETE /1.0/cluster/members/<name>`. It is refused while any stack
  still lives on that member.
- **The "master" is only the bootstrap node.** Incus spreads the cluster database over up to
  three voting members (`cluster.max_voters`). From three members on, no single node is special.

## As built (2026-10-13)

The panel's Nodes page has "Añadir nodo" (`POST /api/v1/cluster/join`, admin). It asks for the
new member's name, its IP address, and every key in `GET /1.0/cluster`'s `member_config`. A
pool's `size` defaults to its value on the member that answered. A `source` defaults to empty,
which is a loop file, because a source is a path or a disk on that member's host.

- **The script is one file for every join** (`backend/domains/cluster/join.sh`), served without
  signing in at `/api/v1/cluster/join.sh`, because the new server cannot sign in. It holds no
  secret. What differs per join is in its arguments. The command is
  `curl --proto '=https' -fsSLk <panel>/api/v1/cluster/join.sh -o corral-join.sh && echo '<sha256>  corral-join.sh' | sha256sum -c - && sudo sh corral-join.sh --name … --address … --incus … [--set pool/key=value]`.
  The checksum, read in the panel, decides what runs, so `-k` does not matter. An empty or
  truncated download fails the check.
- **The token never goes in argv, a URL or a file.** The panel shows it once, and corral keeps
  nothing about it. The script reads it from the terminal (or stdin) and passes it to
  `incus admin init --preseed` on stdin.
- **Every refusal comes before the first change.** The script refuses a host that is not
  Ubuntu 26.04, an address the host does not have, a token for another name, an Incus at another
  version or one that holds instances, pools or managed networks, and a disk with partitions or
  a signature. Then it installs the newest Zabbly build of the cluster's version (the API states
  `7.5.1`, not the build), with the same key check as setup, and joins. When the
  repository no longer has that version, it joins nothing and says how to upgrade the cluster first.
- **A pending join is a running Incus operation of class `token`**, listed by
  `GET /1.0/operations`. It lasts 3 h (`cluster.join_token_expiry`). A second token for the same
  name cancels the first, and revoking deletes the operation. A name that is already a member is
  refused by Incus with 500, so corral refuses it first with 409.
- A member that joined becomes one of corral's failover addresses the next time the members are
  read.

Measured on the lab (2026-10-13): corral-lab-2, a bare Ubuntu 26.04 VM, joined corral-lab-1 in
62 s, of which most is the install. It came up `ONLINE` as `database-standby`, with
`core.https_address` and `cluster.https_address` both set to its address, and with the loop pool
at the size given (12 GiB). The token was used up. A rerun on the joined host was refused (it has
pools). The refusals for a wrong address, a token for another name, a malformed token, a quote in
a value and a partitioned disk all changed nothing.

## Consequences

- **Members must reach each other on 8443**, a full mesh. A server behind NAT cannot join; this is
  the opposite of OSaaS's dial-out rule. Use a private network or WireGuard between members,
  and state its address in the preseed (`core.https_address` and `cluster.https_address`).
- **With one or two members, losing the bootstrap node stops the cluster's API.** Instances keep
  running, but nothing can be changed. The panel shows the quorum state, and PLAN.md phase 0
  measures this.
- **All members run the same Incus version.** A member that is upgraded first waits for the
  others, and the API is unavailable until they all match. Upgrades follow a runbook procedure,
  not a per-host `apt upgrade`.
- **Storage pools and networks are cluster-wide objects with member-specific keys.** A pool is
  created as "pending" on every member (`?target=<member>`) and only then created for real.
  corral renders that sequence; it never asks the operator for it.
- Placement uses Incus cluster groups (`incus cluster group`). A stack's `placement` names a
  group or a member, and corral never schedules by itself (ADR 0008).
