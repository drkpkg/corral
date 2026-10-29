# ADR 0013

The cluster's domain is a setting, chosen in setup and editable in the panel. DNS records are
written by a DNS provider, and the operator can edit them in the panel.

## Context

The first install is on a LAN. The LAN DNS is a dnsmasq instance, which already runs in the cluster as
an unmanaged container. It resolves names on the internet but holds no local names. Kerberos needs
an FQDN that every client resolves (ADR 0011), and routes need hostnames (ADR 0007). The operator
wants the domain to be a parameter rather than something fixed, and wants to edit the records from
the panel.

## Decision

### The domain

- **`cluster.domain` is a cluster setting**, for example `home.example.local`. Setup asks for it,
  and the panel edits it. No domain is written into code, packaging or examples. Examples use
  `${cluster.domain}`.
- The names corral needs are derived from it: the panel is `corral.${cluster.domain}` (the label is a
  setting too), and the KDC, when setup creates one, is `kdc.${cluster.domain}`.
- A route can use it: `host: shop.${cluster.domain}`.
- **A domain under `.local` gets a warning, not a refusal.** `.local` is reserved for mDNS
  (RFC 6762). Clients with `nss-mdns`, macOS and iOS may send `.local` lookups only to mDNS, so they
  never reach the LAN DNS. Setup and the panel say so, and suggest `home.arpa` (RFC 8375).
- **Changing the domain is a plan**, not a field save. The plan lists every effect:
  - new records;
  - a new `HTTP/<fqdn>` principal and keytab, with the old ones kept until the end;
  - a new panel certificate;
  - the routes that use `${cluster.domain}`, which get new Caddyfiles;
  - the old records, removed last.

  The **realm does not change**. Setup derives the realm from the domain once, when it creates the
  KDC (ADR 0011), and the realm is fixed after that.

### DNS providers

Each cluster states one provider, and corral never infers it:

| Provider | What corral does |
| --- | --- |
| `manual` | Shows the records it needs, and checks that they resolve through the configured DNS server. It writes nothing. This is the default until a provider is set up. |
| `dnsmasq` | Writes records into a dnsmasq instance **that corral manages**: a `system-dns` stack, or an existing instance after adoption (ADR 0012, with `update: in-place`). |
| `cloudflare` | Public records through the API (PLAN 4.3). |

For `dnsmasq`, records are files written through the Incus files API, as in the ingress
(ADR 0007):

- **A and PTR records**: one file per hostname in a `hostsdir`. dnsmasq picks up a new, changed
  or removed file within 1 s, without a signal (measured on dnsmasq 2.91, 2026-10-12,
  `lab/dnsmasq-reload.sh`). Routes and static names use this path. corral writes one record per
  route rather than a wildcard, so that adding a route never restarts the DNS.
- **SRV records, wildcards and other configuration**: a file in a `conf-dir`. dnsmasq loads
  these only on a restart, and SIGHUP does not load them (measured). corral writes the file, runs
  `dnsmasq --test`, removes the file again if the test fails, and restarts only after a pass.
  A restart stopped answers for 41 ms and empties the cache. corral writes these rarely: the
  Kerberos SRV records, and a wildcard only if the operator asks for one.

### Editing in the panel

- The DNS page lists three kinds of records:
  - **derived records**, from routes and the system names. These are read-only on the page, and
    you edit their source instead;
  - **static records**, added by the operator (`gb`, a printer), stored in corral's database and
    written by the provider;
  - with `dnsmasq`, the **records corral did not write**, read-only.
- Every edit is a small plan, applied by id, like any other change (ADR 0005).

## Consequences

- On the first install, the provider is `manual` until the existing dnsmasq is adopted (PLAN 2.6).
  Until then, the operator adds the records that setup prints by hand.
- Clients use this DNS only if they are told to: through the router's DHCP DNS option, or through a
  forward for the domain on the router. corral cannot check clients, and says so.
- Instances on a member's bridge cannot reach a DNS published on the member's address with
  `nat=true` (ADR 0007). For instances to resolve the domain, the bridge's own dnsmasq has to forward it
  (`raw.dnsmasq: server=/<domain>/<dns instance address>`). On a bridge that corral did not create,
  setup prints that change rather than making it (ADR 0010).
