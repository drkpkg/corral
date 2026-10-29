# ADR 0011

People sign in to corral as Kerberos principals. Setup finds a realm or creates one, and creates
the first admin as a native user. root never signs in.

## Context

ADR 0003 carried over OSaaS's local users with session cookies and bearer tokens. corral is for one
team on its own servers. The operator wants identities that are native to the hosts (one user
that exists on the machine and in the realm) rather than a separate user table, and wants root
kept out.

## Decision

### The realm

- Setup **looks for an existing realm**: `default_realm` in `/etc/krb5.conf`, plus the
  `_kerberos._udp` SRV records of the host's domain. A realm counts as found only when its KDC
  answers for it, and the operator then confirms it. A `krb5.conf` that a package installed can
  name an example realm: the Arch/Manjaro default names `ATHENA.MIT.EDU` (seen 2026-10-12).
- **If no realm is found**, setup installs an MIT KDC (`krb5-kdc`, `krb5-admin-server`) on the corral
  host. It creates the realm, which the operator confirms (default: `cluster.domain` in upper
  case, ADR 0013), and stashes the master key. The realm is fixed from then on. Changing the domain
  later does not change it.
- Kerberos needs the clock in sync and an FQDN that every client resolves. Setup checks both and
  refuses to continue without them (ADR 0010).

### Principals and the first admin

- corral's service principal is `HTTP/<fqdn>@REALM`. Its keytab is
  `/etc/corral/http.keytab`, mode 0400, owned by `corral`.
- Setup creates the **first admin** in three places:
  - a native Linux user, with the name the operator chooses, in the `sudo` group;
  - the principal `<user>@REALM`, with a password the operator enters twice (it travels on stdin,
    never in argv);
  - the role `admin` in corral.
- Roles stay as in ADR 0003 (`viewer`, `operator`, `admin`). The role map lives in corral's
  database, keyed by principal. A principal that the KDC authenticates but that has no role is
  refused, not treated as a viewer.

### Signing in

- **Panel**: a form takes the user name and password in the request body, over HTTPS only
  (ADR 0010). The backend gets a TGT with the password, then **requests a ticket for
  `HTTP/<fqdn>` and verifies it against the keytab**. Without that second step, a forged KDC could
  vouch for anyone. After that, the session is ADR 0003's: an HttpOnly Redis cookie with CSRF and
  an Origin check. Passwords are never stored or logged, and they are redacted from errors.
- **CLI**: `Authorization: Negotiate` (SPNEGO) with the user's ticket from `kinit`. The CLI checks
  the server's reply (mutual authentication), so a machine in the middle cannot pose as corral.
  A Negotiate request that changes state and carries `Origin` is refused: browsers send a
  ticket by themselves, and the panel never uses SPNEGO.
- **Refused and unavailable are different answers.** krb5's minor code tells a wrong password, an
  unknown principal, or an expired account or password (refused, counted against sign-in
  attempts) apart from an unreachable KDC (503, not counted). Both refusals say the same thing to
  the client, so user names cannot be probed. Measured with a throwaway KDC on 2026-10-12.
- **Failed sign-ins are throttled**: 10 per user name and 10 per address in 15 minutes, checked
  before the KDC is asked.
- **Machines** (the watchdog, scripts): bearer tokens, issued by an admin with a role and an
  expiry. These are the only bearer tokens. No human uses one.
- **root never signs in.** corral refuses the principals `root` and `root/*`, in every realm, and
  any principal mapped to uid 0. It refuses them before it looks up roles, so no role map can
  grant root access.

### Hardening the host (opt-in)

Setup offers one extra step, and it runs only when the operator chooses it:

1. Setup asks the operator to open a **second** SSH session as the new user and run `sudo -n true`.
   It waits until the operator confirms that this worked.
2. It writes `/etc/ssh/sshd_config.d/10-corral-no-root.conf` with `PermitRootLogin no`, runs
   `sshd -t`, and reloads sshd only if that passes.
3. It runs `passwd -l root`.

The current session stays open the whole time. Setup prints the undo commands before it starts.

## Consequences

- The keytab step is tested against a forged KDC: a second realm with the same name, which knows
  the password the attacker chose. It issues a TGT, and its service ticket does not decrypt with
  corral's keytab, so sign-in is refused. With its own keytab it is accepted, which shows the
  refusal comes from the keytab (`backend/tests/infrastructure/test_kerberos_kdc.py`). That test
  also found that python-gssapi raises a failed `step()` only at the next look at the context.
- Developing corral needs MIT krb5's KDC binaries (`krb5kdc`, `kadmin.local`) on the machine:
  `make verify` runs throwaway realms (k5test), and fails rather than skips without them.

- corral talks to Incus with its TLS client certificate (ADR 0002). Kerberos covers people signing
  in to corral, never corral's own calls to Incus.
- A setup-created KDC is a single point of failure for signing in. Sessions that already exist
  keep working until they expire. Backing up the KDC database belongs in the runbook.
- Single sign-on in the browser (SPNEGO from the panel) is not offered. It needs `kinit` and
  browser settings on every client. It can be added later on the same keytab without changing
  this ADR's rules.
- Joining corral to an existing realm later (FreeIPA, AD) is a realm change, not a migration of
  users. Roles are keyed by principal, so the map is rewritten once.
