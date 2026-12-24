"""
The ingress stack's manifest (ADR 0007): one per member that hosts routes, made from this
template when an admin enables the ingress on the member, and applied like any other stack.

Caddy listens on the cluster's ingress ports inside the container, and two proxy devices with
`nat=true` publish them on the member's address. `nat=true` needs a pinned address on eth0, which
`${services.caddy.ipv4}` asks for (ADR 0014).
"""

import re

ROLE = "ingress"
IMAGE = "docker.io/library/caddy:2"     # Alpine, with BusyBox: also the canary of a verification

TEMPLATE = """\
# The ingress of member @MEMBER@ (ADR 0007), made by corral. Routes are not written here: each
# stack's routes become one file per hostname in the Caddy instance.
apiVersion: corral/v1
kind: Stack
metadata:
  name: @NAME@
  project: default
  description: Caddy for every route on @MEMBER@
spec:
  placement: {member: @MEMBER@}
  volumes:
    caddy-data: {size: 1GiB}        # the internal CA and its certificates
  services:
    caddy:
      image: {oci: @IMAGE@}
      resources: {cpu: 1, memory: 256MiB, disk: 2GiB}
      mounts:
        - {volume: caddy-data, path: /data}
      files:
        - path: /etc/caddy/Caddyfile
          content: |
            # Written by corral (ADR 0007). Each route is a file of its own, imported below.
            {
            \thttp_port ${cluster.ingress.http_port}
            \thttps_port ${cluster.ingress.https_port}
            }
            import /etc/caddy/route-*.caddyfile
      probes:
        ready: {exec: [wget, -q, -O, /dev/null, "http://127.0.0.1:2019/config/"], timeout: 60s}
      incus:
        devices:
          http:
            type: proxy
            listen: "tcp:${stack.member_address}:${cluster.ingress.http_port}"
            connect: "tcp:${services.caddy.ipv4}:${cluster.ingress.http_port}"
            nat: "true"
          https:
            type: proxy
            listen: "tcp:${stack.member_address}:${cluster.ingress.https_port}"
            connect: "tcp:${services.caddy.ipv4}:${cluster.ingress.https_port}"
            nat: "true"
"""
SERVICE = "caddy"


def stack_name(member: str) -> str | None:
    """`ingress-<member>`, or None when the member's name cannot derive a stack name."""
    name = "ingress-" + re.sub(r"[^a-z0-9-]+", "-", member.lower()).strip("-")
    return name if re.fullmatch(r"[a-z0-9]([a-z0-9-]{0,28}[a-z0-9])?", name) else None


def manifest(member: str) -> str:
    name = stack_name(member)
    if name is None:
        raise ValueError(f"member {member!r} does not derive a stack name")
    return TEMPLATE.replace("@NAME@", name).replace("@MEMBER@", member).replace("@IMAGE@", IMAGE)
