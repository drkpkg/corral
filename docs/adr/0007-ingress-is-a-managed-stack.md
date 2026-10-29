# ADR 0007

The ingress is a system stack: a Caddy container on each member that publishes routes.

## Context

In OSaaS, Caddy is installed on every host, and the agent writes `/etc/caddy/conf.d/<fqdn>.caddyfile`,
validates it and reloads. Using Caddy's admin API once deleted every custom domain on a host,
because `POST /load` and Caddyfile reloads do not compose. corral has no host agent (ADR 0002).

## Decision

- corral ships a built-in stack, `system-ingress`, with one Caddy instance per member that hosts
  stacks with routes. It listens on the cluster's **ingress ports** on the member's address,
  through a proxy device. The ports are a cluster setting. **The default is 9080 and 9443, not
  80 and 443**, so corral can be added to a host where something else already serves the web (and
  10080 is avoided because browsers block it). An operator who frees 80 and 443 can set them. The proxy uses
  `nat=true` on an address the member really holds; a DNAT on an address the host does not hold
  silently never matches.
- Routes declared by stacks are written as **one file per hostname** into the ingress instance
  through the Incus files API. Then corral runs `caddy validate` and `caddy reload` through
  `/exec`. A file that fails validation is removed again before the reload. The admin API is
  never used.
- A route reaches its service by the service's address on the member's bridge (ADR 0008).
- TLS is stated by the operator per cluster, never inferred:
  - `internal`: Caddy's own CA (`tls internal`), for LAN hostnames that ACME cannot reach.
    Each client installs the CA's root once, and the root lives on the `caddy-data` volume;
  - `caddy`: ACME on the member. It needs the ingress ports to be 80 and 443, and is refused
    otherwise;
  - `edge`: TLS ends at Cloudflare or another proxy, and Caddy serves plain HTTP on a private port;
  - `tunnel`: a cloudflared instance in the same system stack.

  OSaaS got 308 loops and 521s from inferring this.
- DNS records are published per route by the cluster's DNS provider (`manual`, `dnsmasq` or
  `cloudflare`, ADR 0013), pointing at the member that hosts the stack. A move (ADR 0008) updates
  them as one of its steps.

## Consequences

- On non-standard ports, route URLs carry the port (`https://shop.<domain>:9443`). A proxy that
  already owns 80 and 443 on the host can forward chosen hostnames to the ingress port. corral does
  not configure that proxy unless it is adopted (ADR 0012).
- A `nat=true` proxy cannot be reached from instances on the same bridge: a query from the bridge
  to the member's published DNS port timed out, while the same query from the LAN was answered
  (seen 2026-10-12). The cause is stated in Incus's own log: "IPv4 bridge netfilter not enabled.
  Instances using the bridge will not be able to connect to the proxy listen IP"
  (`br_netfilter` not loaded). A stack that needs another stack goes through
  `${services.<name>.host}` or a route's internal address, never the member's published port.

- The ingress is upgraded like any stack: its manifest is in the repository and applied by
  corral. If it is broken, routes are down, but the API (which corral reaches directly) is not.
- The external watchdog (OSaaS ADR 0019) probes every published route from outside the
  cluster. Every Cloudflare incident OSaaS had answered 200 from inside.

## As built (2026-10-13, PLAN 4.1 and 4.2, mode `internal`)

- **Enabling the ingress** is an admin action per member (`corral ingress enable <member>`, or the
  Cluster page). It stores the stack `ingress-<member>` from `backend/domains/ingress/template.py`
  with role `ingress`, and plans it. The plan is read and applied like any other. Names starting
  with `ingress-` are reserved for these stacks.
- **Caddy listens inside its container on the ingress ports themselves** (`http_port` and
  `https_port` in its Caddyfile), and the proxy devices publish the same ports on the member. The
  URLs Caddy builds then carry the right port. Its automatic HTTP to HTTPS redirect still dropped
  the port (measured: `https://host/` for `https_port 9443`), so every route file writes its own
  `redir` to `https://<host>:<port>{uri}`.
- **The proxy's `nat=true` needs a pinned address.** The ingress manifest uses
  `${services.caddy.ipv4}`. The planner picks it from the top of the bridge's subnet, skipping
  leases, reservations and every pinned address in every project. Once the instance exists, its
  device is the record (ADR 0014).
- **A route file** is `/etc/caddy/route-<host>.caddyfile`, imported by the ingress's Caddyfile,
  and its first line names the owning stack's id. Steps read that header back before they
  overwrite or remove a file. A file without the header, or with another stack's, is refused,
  never overwritten. A file `caddy validate` refuses is taken back out, or the previous one put
  back, before anything is reloaded.
- **Every written route is checked from corral's host**, the way a LAN client asks: HTTPS to the
  member's address with the route's name as SNI and Host, and plain HTTP, which must redirect to
  the HTTPS URL with its port. A 502, 503 or 504 means the service did not answer Caddy.
- **The TLS mode is a cluster setting** (`ingress_tls`, Ajustes in the panel or
  `corral cluster settings --ingress-tls internal`). Until it is stated, a plan with routes is
  refused. Only `internal` is built. The ingress CA's root is downloadable from the panel
  (`GET /api/v1/cluster/members/<member>/ingress/ca.crt`), for clients to install once.
- **The ingress is not deleted while it serves another stack's route**, and deleting a stack
  removes its route files first. Removing a file from a stopped ingress needs no reload: Caddy
  reads what is left when it starts.
- DNS is the `manual` provider for now: each plan notes the record a route needs
  (`<host> → <member address>`).
