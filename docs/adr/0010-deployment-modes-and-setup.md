# ADR 0010

corral runs on the bootstrap member or on a separate control host. `corral setup` detects what a
host already has, proposes what is missing, and never destroys what exists.

## Context

The first install is a LAN server that may already run Incus with instances on it. Later servers
join as members (ADR 0001). The operator wants one installer that works on a bare host and on a
host that is already in use, and that tells them what it found before changing anything.

## Decision

- **Two deployment modes**, from the same `.deb`. The mode is stated during setup, never inferred.
  - `co-located`: corral runs on a member, normally the bootstrap one. This is the default for a
    cluster of one.
  - `control`: corral runs on a host that is not a member and reaches every member on 8443.
    That host needs no Incus server.
- In both modes corral talks to Incus only over the REST API with its client certificate
  (ADR 0002), including on its own host. There is one code path, and no unix-socket shortcut.
- corral's own services are the control plane: the API, the three workers, PostgreSQL, Redis and,
  when setup creates one, the KDC (ADR 0011). They run on the corral host as native packages and
  systemd units. They never act on that host at runtime. ADR 0002's "nothing on the host" rule is
  about work on members, and it still holds: a running corral writes nothing on any host.
- **The panel and API listen on their own port** (`CORRAL_LISTEN`, default `:7443`). They never use
  the ingress ports (ADR 0007) or 8443.
  A broken ingress never takes the panel down.
- **The panel is HTTPS only**, even on a LAN, because the login form carries a password
  (ADR 0011). Setup generates a certificate for the host's FQDN, or takes one the operator
  provides.

## `corral setup`

`corral setup` is the installer, run once by the operator with sudo, and rerunnable. Each check has
three outcomes: present, absent, or unknown. **Unknown stops that step.** It is never treated as
absent. Every change is shown and confirmed before it runs.

| Check | Present | Absent |
| --- | --- | --- |
| OS is Ubuntu 26.04, clock synced, FQDN resolves | continue | refuse, saying what is wrong |
| Docker on a member | refuse (ADR 0002) | continue |
| Incus server (`co-located`) | read version and clustering | install the newest tested version the Zabbly repository offers. If it only has newer ones of the same series, ask first. The repository keeps only its last few versions, so an exact pin stopped installing within ten weeks |
| Incus clustered | register the cluster | standalone with instances: offer `cluster enable` (PLAN 0.9); bare: bootstrap a cluster of one from a preseed |
| Trust for corral's client certificate | reuse | `co-located`: add it locally; `control`: the operator pastes a trust token made on a member |
| Bridge network | record it | create it |
| Storage pool for stacks | record it, with its driver. A `dir` pool is recorded as reporting no usage and enforcing no quota (ADR 0008) | create a btrfs pool, either on a disk **named by the operator** (refused if it holds a filesystem or partitions) or on a loop file with **a size the operator chooses** |
| Ports for the panel and the ingress | continue | taken (by a host process or an unmanaged proxy device): propose others and refuse to reuse them |
| `cluster.domain` | — | ask for it, with a warning on `.local` (ADR 0013) |
| LAN names (`corral.<domain>`, `kdc.<domain>`, the Kerberos SRV records) | continue | DNS provider `manual`: print the records to add, and wait until they resolve. Setup never writes to a DNS server that it does not manage |
| PostgreSQL, Redis | create corral's database and role in the existing server | install the packages |
| Kerberos realm | ADR 0011 | ADR 0011 |
| Existing instances, volumes, projects | inventory them as unmanaged (ADR 0012) | nothing to do |

- Setup never deletes, renames, reformats or reconfigures an existing Incus object, database or
  disk. The worst thing it can do to an existing host is refuse to continue.
- The setup's answers and findings are written to `/etc/corral/setup.json`, with secrets
  removed. A rerun shows what changed since that file was written.

## As built (2026-10-12)

`setup/corral_setup/` runs its steps in this order:

1. system;
2. incus;
3. bridge;
4. pool;
5. ports;
6. postgresql;
7. redis;
8. kerberos;
9. admin-user;
10. tls;
11. config;
12. schema;
13. register;
14. admin-role;
15. service;
16. dns;
17. root-hardening.

`--answers FILE` makes a run repeatable. Secrets never go in that file: the admin's password comes
from `CORRAL_SETUP_ADMIN_PASSWORD` or a prompt.

On a bare lab VM, a full run produced a working install, and a second run found every step present
and changed nothing. The run found five things this design did not foresee:

- **apt installs Recommends by default.** With PostgreSQL, Redis and the KDC as Recommends,
  installing the package pulled them all in before setup could propose anything. They are
  Suggests now.
- **A minimal 26.04 has no `gpg`**, which checking the Zabbly key needs. Setup installs it.
- **kadmind does not start without `/etc/krb5kdc/kadm5.acl`**, and the Kerberos step still
  reported present. The step now writes an empty ACL (no remote administrators), and it detects
  `krb5-kdc` and `krb5-admin-server` as active, not just installed.
- **The panel's CA in `/etc/corral` is unreadable by users**, because that directory is 0750
  root:corral. Clients use the copy in `/usr/local/share/ca-certificates/corral-ca.crt`.
- **A bridge on a subnet the host already routes cuts the host off.** Setup refuses one that
  overlaps any route.
- **`incus storage create` and its siblings read YAML from a stdin that is not a terminal**, and
  wait for its end. Every command setup runs gets `/dev/null` as stdin unless it is given input.
- **An Incus that setup did not install may lack `btrfs-progs`**. The pool step installs it.

On a VM built to look like the LAN server (`lab/make-gb-like.sh`: a cluster of one on a `dir` pool,
`edge` holding 80 and 443, `db` with a host bind mount, domain `home.example.local`):

- setup left `db`, `edge`, the `dir` pool and the bridge unchanged: same PIDs, same expanded
  config hash;
- it added the loop pool and corral's trusted certificate, and detected by `st_dev` that the
  loop file shares the `dir` pool's filesystem;
- the three ways in worked;
- the API grew the pool (10 to 12 to 13 GiB), and refused a shrink (422) and a grow without a CSRF
  token (403);
- a second run found all 17 steps present (`lab/check-sign-in.sh`, `lab/check-cluster-api.sh`).

Other choices made while building:

- PostgreSQL uses peer authentication, so there is no database password.
- Redis is corral's own instance (`corral-redis.service`). It has no TCP port and listens on a
  0700 socket, because sessions live in it.
- The client key goes on stdin to `corral-manage cluster register`, and its file is removed once
  the database holds it encrypted.
- The admin's local password field is `*`, so the only password is the one in the KDC.

## Consequences

- In `co-located` mode, losing the bootstrap member also loses corral. With one or two members
  the cluster's API is gone too (ADR 0001), so corral has nothing to manage anyway. Starting at
  three members, `control` mode or a later move of corral's services is the answer.
- `control` mode needs a stable route to every member on 8443. On a LAN, that is the LAN itself.
- `cluster enable` on a standalone server with running instances was measured on 2026-10-12
  (PLAN 0.9). The instances kept running, with no gap and no packet loss, and dnsmasq on the
  bridge restarted. Setup offers it, with two consequences that it states before running it:
  - `cluster.https_address` has to be set to a real address first, because a wildcard is refused;
  - **the API presents a new certificate** (`cluster.crt`) afterwards, so every existing client
    and remote has to trust it again. Setup prints the new fingerprint.
- **Pools grow from the panel; they never shrink.** Growing a loop-backed btrfs pool is a
  `PATCH` of its member-specific `size` with `?target=`. Measured on 2026-10-12 (`lab/loop-pool-grow.sh`):
  10 GiB to 20 GiB took 92 ms, while an instance kept writing with no gap. A shrink is refused
  by Incus ("Pool cannot be shrunk"), and the panel does not offer it.
- **A loop file is sparse**: a 20 GiB pool used 480 MB of the host's disk. The host filesystem
  can fill before the pool does, and then the pool's writes fail. A create or a grow is refused
  unless the backing filesystem's free space covers the new size minus the pool's current use.
  corral reads that free space from a `dir` pool on the same filesystem, because nothing else in the
  API reports it. Nothing in the API says which `dir` pool shares the filesystem either, so the
  pairing is recorded per pool and member (`PoolBacking`). Setup records it after comparing
  `st_dev` on the host. An admin can state it in the panel. Where there is no such pool, the free space is unknown, and the grow is refused
  (ADR 0005).
- The installer is the only part of corral that touches the host it runs on: packages, systemd
  units, sshd when the operator opts in (ADR 0011), and the files under `/etc/corral`.
