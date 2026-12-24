# The stack manifest (`corral/v1`)

This document is the prose for the manifest format. The authority is the JSON Schema,
`schema/stack.v1.json`: the backend validates with it and fills in the defaults it states, and
`make check-manifest-schema` checks that every field has a change class and that
`examples/stacks/` validates. For the reasons behind the format, see ADR 0004, ADR 0005, ADR 0006
and ADR 0014.

`corral validate stack.yaml` checks a manifest without storing it. `corral plan stack.yaml`
stores it as a revision and prints the plan; `corral apply <plan id>` applies that plan.

## Shape

```yaml
apiVersion: corral/v1
kind: Stack
metadata:
  name: shop                    # [a-z0-9-]{1,30}; derives every name (ADR 0009)
  project: default              # Incus project; must exist, corral never creates it implicitly
  description: Web shop and its database
spec:
  placement: {group: ssd}       # or {member: node-02}; required (ADR 0008)
  secrets: {...}
  volumes: {...}
  services: {...}
  backups: {...}                # optional
```

## `secrets`

```yaml
secrets:
  db-password: {generate: {length: 32, alphabet: alnum}}   # created once, never rotated by apply
  smtp-password: {provided: true}                          # set in the panel; apply refuses until set
```

Values are never part of a revision. You use them as `{secret: db-password}`. A provided secret is
set with `corral secret set <stack> <name>`, which reads the value from stdin or a prompt, never
from argv. Rotation is its own operation, which also restarts the services that use the secret.

## `volumes`

```yaml
volumes:
  pgdata:
    pool: default           # optional; the cluster's default pool
    size: 20GiB             # quota; booked against the pool (ADR 0008)
    backup: true            # part of the backup set
```

The volume `pgdata` of the stack `shop` is the Incus custom volume `shop-pgdata` on the stack's
member. You can grow `size` (change class `live`). Shrinking it is refused.

## `services`

```yaml
services:
  db:
    type: container                         # container | vm
    image: {oci: docker.io/library/postgres:16}  # or {incus: images:debian/13}
    update: recreate                        # recreate | blue-green | in-place (ADR 0006, 0012)
    resources:
      cpu: 2                                # limits.cpu; overcommit governed by the cluster
      memory: 2GiB                          # hard limit; soft limits derived (low/high)
      processes: 2000
      disk: 10GiB                           # the root disk's quota; 8GiB when absent
    env:
      POSTGRES_PASSWORD: {secret: db-password}
      POSTGRES_DB: shop
    mounts:
      - {volume: pgdata, path: /var/lib/postgresql/data}   # readonly: false unless stated
    files:                                  # written through the files API; class `restart` unless `reload` is set
      - path: /etc/postgresql/conf.d/tuning.conf
        mode: "0644"
        content: |
          shared_buffers = 512MB
    probes:
      ready: {exec: [pg_isready, -U, postgres], timeout: 90s}
    egress:
      allow: [internet]                      # Incus network ACL, allow-only; default denies tcp/25
    gpu: {type: physical, pci: "0000:01:00.0"}  # see "GPUs"; class `restart`
    incus:                                   # escape hatch: raw instance config and devices
      config: {}                             # class `restart`; `user.corral.*` and `security.privileged` refused
      devices: {}

  web:
    image: {oci: docker.io/library/nginx:1.27}
    update: blue-green
    resources: {cpu: 1, memory: 256MiB}
    env:
      DATABASE_URL: "postgres://postgres:${secret:db-password}@${services.db.host}:5432/shop"
    files:
      - path: /etc/nginx/conf.d/default.conf
        content: "..."
        reload: [nginx, -s, reload]          # with `reload`, a change is class `live`
    routes:
      - host: "shop.${cluster.domain}"
        port: 80
        websocket: false
    probes:
      ready: {http: {port: 80, path: /healthz, expect: 200}, timeout: 60s}
      live:  {http: {port: 80, path: /healthz}, every: 30s}
```

### Interpolation

These are the only expressions. There are no conditionals and no loops: templates (phase 6) do
that before a manifest exists. `$${` is a literal `${`, for shell scripts in `files`.

- `${services.<name>.host}`: the service's name on the member bridge, `<instance>.<dns.domain>`,
  where `dns.domain` is the stack network's (`incus` when it sets none). For a blue-green
  service, this is the live slot.
- `${secret:<name>}`: the secret's value, allowed only inside `env` and `files`. A revision that
  uses an undeclared secret is refused.
- `${services.<name>.ipv4}`: the service's static bridge address. Using it makes corral pin
  `ipv4.address` on that instance's `eth0`, which a proxy device with `nat=true` requires. The
  address is picked from the top of the bridge's subnet when the instance is planned, and read
  back from Incus afterwards.
- `${stack.name}`, `${stack.member}` and `${stack.member_address}` (the member's cluster address).
- `${cluster.ingress.http_port}` and `${cluster.ingress.https_port}`: the cluster's ingress ports
  (default 9080 and 9443, ADR 0007).
- `${cluster.domain}`: the cluster's domain (ADR 0013), which a route may use as
  `host: shop.${cluster.domain}`. Changing the domain replans every stack that uses it.

### Probes

- `ready` gates the plan. A step that creates, restarts or replaces a service completes only when
  `ready` passes within `timeout`. A blue-green swap waits for it.
- `live` feeds monitoring only. It never restarts anything by itself (ADR 0005).
- On a member other than corral's own host, `http` and `tcp` need that member's ingress enabled
  (ADR 0014). `exec` does not.
- These probe kinds exist: `http`, `tcp` and `exec`. A probe's result has three states (`pass`,
  `fail`, `unknown`), and "could not run the probe" is `unknown`, never `fail`.

## `backups`

```yaml
backups:
  schedule: "0 3 * * *"             # in the time zone of corral's host
  target: s3-main                   # a backup target declared on the cluster, not in the manifest
  retention: {daily: 7, weekly: 4}  # optional; {daily: 7} when absent
  pre:                              # optional; run in order before the volumes are frozen
    - service: db
      exec: [sh, -c, "pg_dump -U postgres shop > /var/lib/postgresql/data/dump.sql"]
      timeout: 10m                  # the default
  verify:                           # optional; how far the newest backup is checked, and when
    schedule: "0 5 * * 0"           # the default
    restore: false                  # true: start an isolated copy of the stack from it
    beforeDelete: true              # the default: a last backup before the stack is deleted
    acceptUnknownSpool: false       # only with restore; see below
```

- The volumes backed up are the ones with `backup: true`, and there has to be one.
- A schedule has five fields: minute, hour, day of the month, month and day of the week (0 and 7 are
  Sunday). Each takes `*`, lists, ranges and steps.
- `retention` says how many days, weeks and months keep their newest scheduled backup. A key left out
  keeps none. The newest backup is always kept, and a backup taken by hand is never deleted by
  retention.
- A `pre` command that fails, runs out of time or cannot be run fails the backup, and nothing is
  frozen. It runs under `timeout`, which the image has to have. `${...}` in it is the shell's.
- Write a dump to a file on a volume that is backed up. What a command prints is kept only to explain
  a failure.
- Changing `backups` needs no update of the instances: the plan has no actions, and applying it
  changes the schedule.
- `verify` says how far the newest backup is checked. By default corral reads it back from the
  target and the backup is `readable`. With `restore: true`, corral starts a temporary copy of the
  stack from it, and the backup is `verified` once the copy's ready probes pass.
- With `beforeDelete`, deleting the stack first takes a backup and checks it to that same level. A
  delete plan can ask for less, with `corral plan --delete <stack> --last-backup <level>`, where the
  level is `readable`, `stored` or `none`. A stack whose first apply with `backups` did not complete
  can only be deleted without one.
- Incus does not always say how much room the member has to receive a backup in. corral then refuses
  the copy, unless `acceptUnknownSpool` is `true`.

A restore writes into the *target*
stack's volumes through an explicit volume map. In OSaaS, a dev restore without one nearly
overwrote production's volume (2026-10-04).

### The copy that `verify.restore` starts

The copy runs on the stack's own member, on a network that reaches nothing else. Each run takes the
stack's disk and memory a second time on that member while it lasts, and is refused when either is
short. What the copy leaves out, and why there can be none, is in the notes of the stack's plan.

| In the manifest | In the copy |
|---|---|
| `type`, `image`, `resources`, `env`, `files`, `mounts`, `secrets`, `probes.ready` | kept; the secrets are the backup's |
| `incus.config`: `limits.*`, `security.nesting`, `security.secureboot`, `security.csm`, `security.syscalls.*`, `security.guestapi*`, `security.idmap.*`, `linux.sysctl.*`, `cloud-init.*`, `user.*`, `oci.*` | kept |
| `routes`, `probes.live`, `egress`, `update` | left out |
| `incus.config`: `boot.*`, `snapshots.*`, `migration.*`, `cluster.*`, `placement.*`, `security.protection.*` | left out |
| a `proxy` device that listens on the member | left out |
| a volume without `backup: true` | made empty |
| `gpu`, any other device, a `proxy` with another `bind`, and any other `incus.config` key | there is no copy |
| `${services.<name>.ipv4}` outside a `proxy` that is left out | there is no copy |
| a volume with `backup: true` that no service with a ready probe mounts | there is no copy |

- A service that needs another stack, the internet or DNS to become ready does not become ready in
  the copy, and the check fails.
- cloud-init runs again in the copy, with no network to install packages from.
- One copy runs at a time in the cluster. A second stack's check waits for the first copy to be
  deleted.

## Routes

A route publishes a service through the ingress of the stack's member (ADR 0007):

```yaml
routes:
  - {host: "shop.${cluster.domain}", port: 80}
```

The URL is `https://shop.<domain>:<https port>` (9443 by default), and HTTP on the http port
redirects to it. A plan with routes is refused until the cluster states its ingress TLS mode
(`internal` for now) and the member's ingress is enabled and applied
(`corral ingress enable <member>`). A host routed by another stack is refused. Each plan notes the
DNS record a route needs; until the `dnsmasq` provider (PLAN 4.3), you add it yourself. Caddy
proxies websockets by itself, so `websocket` changes nothing yet.

`display` names the remote desktop protocol a route serves (ADR 0018): `kasmvnc`, `selkies`,
`moonlight-web`, `novnc` or `guacamole`. The route is published like any other; the panel also
lists it in the instance's screen menu, next to SPICE for a VM. The display server runs in the
guest and serves its own web client on the route's origin, with its own password:

```yaml
routes:
  - {host: "desk.${cluster.domain}", port: 8444, websocket: true, display: kasmvnc}
```

## GPUs

```yaml
gpu:
  type: native-context      # physical | native-context | sriov | mdev | mig (Incus's gputype)
  pci: "0000:01:00.0"       # the card on the stack's member; the panel lists them
  # mdev: i915-GVTg_V5_4    # the profile, for type mdev
  # mig: MIG-1b2c…          # the MIG instance's UUID, for type mig
  # gid: 44                 # a container only: the guest group of the device nodes (Incus: 0)
  # mode: "0660"            # a container only: their mode (Incus: 0660)
```

A VM may use `physical`, `native-context`, `sriov` and `mdev`; a container `physical` and `mig`.
It renders to the device `gpu`, a name `incus.devices` may not use. The plan reads the member's
GPUs and every instance on the member, and refuses a card the member does not have, a type the
card does not offer (no render node, no virtual function left, no such mdev profile), and any
sharing of a card that a VM holds whole (`physical`). Containers share a card with each other
and with `native-context` VMs (ADR 0018).

Quote `pci`: unquoted, YAML 1.1 reads `0000:01:00.0` as a base-60 number. The panel's editor
offers the GPUs of `spec.placement.member` there, quoted, with who holds each one, and offers
for `type` only what the service's own `type` may take.

In a container, Incus makes the card's nodes under `/dev/dri` `root:root 0660` unless `gid` and
`mode` say otherwise, so only the guest's root can draw with it. Give them the group of the user
that runs the desktop or the app (`video`, 44 on Debian and Ubuntu, where both `card*` and
`renderD*` then belong to it). Incus recreates the nodes at every start, so a `chmod` inside the
guest does not last. A VM's guest manages its own nodes, and a VM's `gpu` takes neither field.

## A desktop in the browser

The new-instance form's "Escritorio en el navegador" (a stack, a container) writes a manifest that
sets up XFCE and KasmVNC on the first boot and serves them through the ingress. The script is
`frontend/src/app/features/instances/desktop.ts`; corral itself installs nothing (ADR 0018):

```yaml
spec:
  placement: {member: node01}
  secrets:
    desktop-password: {provided: true}       # KasmVNC's password for the user desk
  services:
    app:
      type: container
      image: {incus: "images:ubuntu/26.04/cloud"}   # a cloud variant: cloud-init runs the script
      resources: {cpu: 4, memory: 8GiB, disk: 30GiB}
      gpu: {type: physical, pci: "0000:2b:00.0", gid: 44, mode: "0660"}
      files:
        - path: /usr/local/sbin/corral-desktop
          mode: "0755"
          content: |
            #!/bin/sh
            …                                   # the form writes the whole script
        - {path: /etc/corral-desktop-password, mode: "0600", content: "${secret:desktop-password}"}
      routes:
        - {host: "desk.${cluster.domain}", port: 8444, websocket: true, display: kasmvnc}
      probes:
        ready: {exec: [systemctl, is-active, --quiet, corral-desktop], timeout: 20m}
      incus:
        config:
          "cloud-init.user-data": |
            #cloud-config
            runcmd:
              - [/usr/local/sbin/corral-desktop]
```

The script, run once by cloud-init:
- installs `xfce4`, `xfce4-terminal`, `dbus-x11` and KasmVNC 1.5.0 (amd64; the `.deb` for the
  guest's Debian codename, bookworm's for Ubuntu, checked against its sha256), retrying when a
  mirror is mid-sync;
- creates the user `desk` in `video`, `render` and `ssl-cert`, and sets its KasmVNC password from
  the secret;
- writes `~desk/.vnc`: KasmVNC on `0.0.0.0:8444` over plain HTTP (Caddy proxies to HTTP), the
  GPU's render node when there is one, and an `xstartup` that starts XFCE with `XAUTHORITY` set,
  which snap apps such as Firefox need;
- enables `corral-desktop.service`, which starts the desktop at every boot.

To bring one up: set the secret on the stack's page (the plan is refused until it is set), plan
and apply. The ready probe waits up to 20 minutes for the install. Then add the route's DNS
record, import the ingress CA (Nodos → the member → "CA raíz"), and open the instance's screen
menu, or `https://<name>.<domain>:<https port>`, as `desk`.

Why not by hand: GNOME on Ubuntu 25.10 and later runs only on Wayland, so it never starts in
KasmVNC's X server; without `dbus-x11` the session does not start and the screen stays black;
without `XAUTHORITY` snap apps say "cannot open display"; and KasmVNC's default is HTTPS with its
own certificate, which the ingress answers with a 502.

## What is refused until it is built

A manifest that uses these validates against the schema, and is then refused with the phase that
builds it:

- `egress`;
- any plan that would change, replace or remove something that already exists (PLAN phase 3).

`live` probes are accepted, and a plan notes that they do not run yet (PLAN 5.4).

## What a plan shows

```
stack lab-shop · revision 1 (new) · member corral-lab-1 · plan 4b9879c7-…

  + volume pgdata  1GiB on corral
  + db  docker.io/library/postgres:16, 1 CPU, 512MiB, disk 4GiB
    db: start
    db: wait for ready (exec, 120s)
  + web  docker.io/library/nginx:1.27, 1 CPU, 256MiB, disk 2GiB
    web: write 1 file(s)
    web: start
    web: wait for ready (http, 60s)

  books: 7GiB on corral
```

A plan for an existing stack (phase 3) will show each change with its class:

```
stack shop · revision 7 → 8 · member node-02

  ~ web      replace (blue-green)   image nginx:1.27 → nginx:1.28
  ~ db       restart                env POSTGRES_DB: shop → shop_v2
  ~ db       live                   resources.memory 2GiB → 4GiB
  + route    shop-api.example.com → web:8080

  restarts: db · downtime: db (recreate not needed; restart ~5s)
```

Every line is one `OperationStep`. When the apply happens, the plan's hash must still match
(ADR 0005). Services that others name (`${services.db.host}`) are created and made ready first.
