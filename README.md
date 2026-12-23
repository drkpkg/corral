<p align="center"><img src="frontend/public/favicon.svg" width="72" alt=""></p>

<h1 align="center">corral</h1>

<p align="center">One Incus cluster and the services on it, described by manifests.</p>

![Dashboard](docs/screenshots/dashboard.png)

**Status:** pre-release. It runs one LAN cluster. Stack updates, DNS records and scheduled backups
are not built yet ([PLAN.md](PLAN.md)).

## What it does

- **Stacks from manifests.** A stack is a YAML file: its services, volumes, secrets, routes and
  probes. Every change is a plan, and nothing runs until the plan is applied.
- **The whole cluster in one panel.** Members, instances, storage, images, GPUs, live metrics,
  consoles and terminals, in Spanish or English. Instances that no stack owns are shown and
  managed directly.
- **Ingress per member.** Each route becomes HTTPS on the member that runs the stack.
- **No host agent.** corral talks to the Incus REST API with the cluster's client certificate.
- **Kerberos sign-in.** root never signs in.
- **Installs next to what is already there.** Setup proposes each step and never deletes or
  reformats anything.

| | |
| --- | --- |
| ![Map](docs/screenshots/map.png) | ![Node hardware and GPU](docs/screenshots/node-node01.png) |
| ![Instance](docs/screenshots/instance-llm.png) | ![Storage](docs/screenshots/storage.png) |

## A stack

```yaml
apiVersion: corral/v1
kind: Stack
metadata:
  name: hello
  project: default
spec:
  placement: {group: default}
  services:
    web:
      image: {oci: docker.io/library/nginx:1.27}
      resources: {cpu: 1, memory: 128MiB, disk: 2GiB}
      routes:
        - {host: "hello.${cluster.domain}", port: 80}
      probes:
        ready: {http: {port: 80, path: /, expect: 200}, timeout: 60s}
```

```sh
corral plan hello.yaml     # prints the plan and its id
corral apply <plan-id>
```

The format is in [docs/manifest.md](docs/manifest.md). More examples are in
[examples/stacks](examples/stacks).

## Install

On Ubuntu 26.04:

```sh
make deb                                  # dist/corral_<version>_amd64.deb (needs Docker)
sudo apt install ./dist/corral_*_amd64.deb
sudo corral-setup
```

Setup finds or bootstraps the Incus cluster, finds or creates a Kerberos realm, and creates the
first admin. Running it again changes nothing on a configured host.

## Development

```sh
make install     # virtualenvs for the backend and the CLI
make verify      # every check and test; starts PostgreSQL and Redis in Docker
```

The panel needs Node 22. `npm start` in `frontend/` serves it against a running corral
(`frontend/proxy.conf.mjs`). The Kerberos tests need MIT krb5 with its KDC binaries.

Flask, RQ, PostgreSQL, Redis, Socket.IO and Angular. The decisions are in [docs/adr](docs/adr),
and the panel's design is in [docs/design.md](docs/design.md).
