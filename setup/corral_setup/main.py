"""
`sudo corral-setup [--answers FILE] [--yes]`

Asks what it needs, shows what it found and what it would do, and applies only what is confirmed
(ADR 0010). Run it again at any time: a configured host shows everything present and nothing
changes.
"""

import argparse
import json
import os
import socket
import sys
import traceback

from corral_setup import render
from corral_setup.context import PUBLIC_CA, SETUP_RECORD, Context
from corral_setup.host import CommandFailed, Host
from corral_setup.runner import run_steps
from corral_setup.sizes import parse_size
from corral_setup.steps import ALL
from corral_setup.ui import Abort, Console


def _default_address(host) -> str | None:
    result = host.run(["ip", "-4", "route", "get", "1.1.1.1"], check=False)
    fields = result.stdout.split()
    return fields[fields.index("src") + 1] if "src" in fields else None


def gather(console, host) -> Context:
    console.say("corral-setup: configures this host to run corral (ADR 0010).\n")
    previous = {}
    if os.path.exists(SETUP_RECORD):
        previous = json.load(open(SETUP_RECORD)).get("answers", {})

    domain = console.ask("domain", "cluster domain (cluster.domain, ADR 0013)",
                         previous.get("domain"))
    for problem in render.check_domain(domain or ""):
        if not problem.startswith("warning:"):
            raise Abort(problem)
        console.warn(problem)
        if not console.confirm("accept_domain_warning", "keep this domain?", default=True):
            raise Abort("choose another domain")
    realm = console.ask("realm", "Kerberos realm", previous.get("realm", render.realm_for(domain)))
    admin_user = console.ask("admin_user", "first admin's user name (a native user)",
                             previous.get("admin_user"))
    for problem in render.check_user(admin_user or ""):
        raise Abort(problem)
    address = console.ask("member_address", "this host's LAN address (for Incus, the panel and "
                          "Kerberos)", previous.get("member_address", _default_address(host)))
    if not render.is_ipv4(address or ""):
        raise Abort(f"{address!r} is not an IPv4 address")
    member = console.ask("member_name", "this member's name in the cluster",
                         previous.get("member_name", socket.gethostname().split(".")[0]))
    pool = console.ask("pool", "pool for corral's stacks: {\"kind\": \"existing\"|\"loop\"|"
                       "\"disk\", \"name\": ..., \"size\": ... | \"disk\": ...}",
                       previous.get("pool"))
    if isinstance(pool, str):
        pool = json.loads(pool)
    if pool.get("kind") not in ("existing", "loop", "disk") or not pool.get("name"):
        raise Abort("pool needs a kind (existing, loop or disk) and a name")
    if pool["kind"] == "loop":
        parse_size(pool.get("size", ""))
    if pool["kind"] == "disk" and not str(pool.get("disk", "")).startswith("/dev/"):
        raise Abort("a disk pool needs the disk, named by you (/dev/...)")
    pam = console.confirm("pam_krb5", f"{admin_user} signs in to this host with the Kerberos "
                          f"password (pam_krb5)?", default=True)
    harden = console.confirm("harden_root", "after setup, block root's SSH login and lock its "
                             "password (opt-in, checked first)?", default=False)
    ctx = Context(host=host, console=console, domain=domain, realm=realm, admin_user=admin_user,
                  password_source=_LazyPassword(console), member_address=address,
                  member_name=member, pool=pool, pam_krb5=pam, harden_root=harden)
    ctx.answers = {"domain": domain, "realm": realm, "admin_user": admin_user,
                   "member_address": address, "member_name": member, "pool": pool,
                   "pam_krb5": pam, "harden_root": harden}
    return ctx


class _LazyPassword:
    """Asked only when a principal must be created: a rerun never asks again."""

    def __init__(self, console):
        self.console, self.value = console, None

    def __str__(self):
        if self.value is None:
            self.value = self.console.secret("admin_password", "the admin's Kerberos password")
        return self.value


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="corral-setup", description=__doc__.splitlines()[1])
    parser.add_argument("--answers", help="a JSON file of answers (no secrets)")
    parser.add_argument("--yes", action="store_true", help="apply every proposed action")
    args = parser.parse_args(argv)
    host = Host()
    try:
        console = Console(args.answers, args.yes)
        ctx = gather(console, host)
        record = run_steps(ALL, ctx, console)
    except (Abort, CommandFailed) as error:
        print(f"\ncorral-setup stopped: {error}", file=sys.stderr)
        return 1
    except Exception as error:   # noqa: BLE001 - an installer reports, it does not crash
        with open("/var/log/corral-setup.log", "a") as log:
            traceback.print_exc(file=log)
        print(f"\ncorral-setup stopped by an unexpected error: {type(error).__name__}: {error}"
              f"\n(traceback in /var/log/corral-setup.log). Nothing was undone; run it again "
              f"after fixing the cause.", file=sys.stderr)
        return 2
    host.write(SETUP_RECORD, json.dumps({"answers": ctx.answers, "steps": record,
                                         "installed_by_setup": ctx.installed}, indent=2) + "\n",
               0o640, "root", "corral")
    console.say(f"""
corral is configured.
  panel/API:  https://{ctx.panel_fqdn}:7443
  CA:         {PUBLIC_CA} (give it to every client)
  sign in:    kinit {ctx.admin_principal}
              CORRAL_URL=https://{ctx.panel_fqdn}:7443 CORRAL_CA_FILE={PUBLIC_CA} \\
                corral whoami
  record:     {SETUP_RECORD}""")
    return 0


if __name__ == "__main__":
    sys.exit(main())
