"""
The steps of `corral-setup`, in order (ADR 0010, ADR 0011, ADR 0013). Each one detects first, and
only an `absent` finding carries actions. Nothing here deletes, renames or reformats anything that
was already there.
"""

import base64
import json
import os
import secrets
import ssl
import time
import urllib.request

from corral_setup import incus_version, render, tls
from corral_setup.context import (
    CLIENT_CERT,
    CLIENT_KEY,
    ENV_FILE,
    ETC,
    INGRESS_PORTS,
    KEYTAB,
    MANAGE,
    PANEL_PORT,
    PUBLIC_CA,
    SERVICES,
    STACK_NETWORK,
    TLS_DIR,
    ZABBLY_KEY_FINGERPRINT,
    ZABBLY_KEY_URL,
)
from corral_setup.runner import Action, Finding, Step
from corral_setup.ui import Abort

BRIDGE_CIDR = "10.97.0.1/24"
KADM5_ACL = "/etc/krb5kdc/kadm5.acl"


def _check_bridge_subnet(ctx) -> None:
    routes = ctx.host.run(["ip", "-4", "route", "show"]).stdout
    clashes = render.overlapping_routes(BRIDGE_CIDR, routes)
    if clashes:
        raise RuntimeError(f"the bridge subnet {BRIDGE_CIDR} overlaps a network this host "
                           f"already uses ({'; '.join(clashes)})")
KDC_UNITS = ["krb5-kdc.service", "krb5-admin-server.service"]


def incus_query(ctx, path: str):
    result = ctx.host.run(["incus", "query", path], check=False)
    if result.returncode != 0:
        return None
    return json.loads(result.stdout)


class System(Step):
    name = "system"

    def detect(self, ctx) -> Finding:
        host = ctx.host
        if os.geteuid() != 0:
            return Finding("refused", "run corral-setup as root (sudo)")
        release = render.parse_env(host.read("/etc/os-release")) if host.exists(
            "/etc/os-release") else {}
        if release.get("VERSION_ID", "").strip('"') != "26.04":
            return Finding("refused", f"Ubuntu 26.04 is required, not "
                           f"{release.get('PRETTY_NAME', 'unknown').strip(chr(34))}")
        synced = host.run(["timedatectl", "show", "-p", "NTPSynchronized", "--value"],
                          check=False).stdout.strip()
        if synced != "yes":
            return Finding("refused", "the clock is not synchronised (timedatectl): Kerberos "
                           "refuses tickets from a skewed clock. Enable systemd-timesyncd or "
                           "chrony, then run setup again.")
        docker = [p for p in ("docker.io", "docker-ce", "docker-ce-cli")
                  if host.package_installed(p)] or (["docker"] if host.which("docker") else [])
        if docker:
            return Finding("refused", f"Docker is installed ({', '.join(docker)}). A member "
                           f"never runs Docker: its FORWARD DROP silently cuts Incus bridges "
                           f"(ADR 0002).")
        return Finding("present", "Ubuntu 26.04, root, clock synchronised, no Docker")


class Incus(Step):
    name = "incus"

    def detect(self, ctx) -> Finding:
        host = ctx.host
        if not host.which("incus"):
            return Finding("absent", "Incus is not installed", [
                Action(f"add the Zabbly repository (key {ZABBLY_KEY_FINGERPRINT[-16:]}) and "
                       f"install its newest tested Incus "
                       f"({incus_version.text(incus_version.OLDEST)} to "
                       f"{incus_version.text(incus_version.NEWEST_TESTED)})",
                       lambda: self._install(ctx)),
                Action(f"bootstrap a cluster of one, {ctx.member_name} at {ctx.member_address}, "
                       f"with pool {ctx.pool['name']} and bridge incusbr0",
                       lambda: self._bootstrap(ctx)),
            ])
        server = incus_query(ctx, "/1.0")
        if server is None:
            return Finding("unknown", "incus is installed but its API did not answer "
                           "(is incus.service running?)")
        env = server.get("environment", {})
        version = env.get("server_version")
        if env.get("server_clustered"):
            members = incus_query(ctx, "/1.0/cluster/members?recursion=1") or []
            mine = [m for m in members if m.get("server_name") == env.get("server_name")]
            if mine:
                ctx.member_name = mine[0]["server_name"]
                ctx.member_address = mine[0]["url"].split("//", 1)[1].rsplit(":", 1)[0]
            return Finding("present", f"Incus {version}, clustered: member {ctx.member_name} "
                           f"at {ctx.member_address}, {len(members)} member(s)",
                           record={"version": version, "member": ctx.member_name})
        instances = incus_query(ctx, "/1.0/instances?all-projects=true") or []
        if not ctx.console.confirm("cluster_enable",
                                   f"Incus {version} is standalone with {len(instances)} "
                                   f"instance(s). Enable clustering? Instances keep running "
                                   f"(PLAN 0.9), but the API certificate changes and every "
                                   f"existing client must trust it again", default=False):
            return Finding("refused", "corral manages a cluster, even of one (ADR 0001); "
                           "clustering was not enabled")
        return Finding("absent", f"Incus {version} is not clustered", [
            Action(f"set cluster.https_address to {ctx.member_address}:8443 and enable "
                   f"clustering as {ctx.member_name}", lambda: self._enable(ctx)),
        ])

    def _install(self, ctx):
        host = ctx.host
        if not host.which("gpg"):
            host.apt_install(["gpg"])
        with urllib.request.urlopen(ZABBLY_KEY_URL, timeout=30) as response:   # noqa: S310
            key = response.read().decode()
        result = host.run(["gpg", "--show-keys", "--with-colons"], input=key)
        fingerprints = [line.split(":")[9] for line in result.stdout.splitlines()
                        if line.startswith("fpr:")]
        if ZABBLY_KEY_FINGERPRINT not in fingerprints:
            raise RuntimeError(f"the Zabbly key's fingerprint is not {ZABBLY_KEY_FINGERPRINT}")
        host.write("/etc/apt/keyrings/zabbly.asc", key)
        host.write("/etc/apt/sources.list.d/zabbly-incus-stable.sources",
                   "Enabled: yes\nTypes: deb\nURIs: https://pkgs.zabbly.com/incus/stable\n"
                   "Suites: resolute\nComponents: main\nArchitectures: amd64\n"
                   "Signed-By: /etc/apt/keyrings/zabbly.asc\n")
        build = self._choose_build(ctx)
        host.apt_install([f"incus={build.package}", f"incus-client={build.package}",
                          "btrfs-progs"])
        ctx.installed.append("incus")

    def _choose_build(self, ctx) -> incus_version.Build:
        ctx.host.run(["apt-get", "update", "-qq"])
        builds = incus_version.offered(ctx.host.run(["apt-cache", "madison", "incus"]).stdout)
        build = incus_version.choose(builds)
        if build is None:
            raise RuntimeError(f"the Zabbly repository offers no Incus that corral supports "
                               f"({incus_version.text(incus_version.OLDEST)} or later, same "
                               f"series); it has {', '.join(b.name for b in builds) or 'none'}")
        if not build.tested and not ctx.console.confirm(
                "incus_untested", f"the repository only has Incus {build.name}, newer than the "
                f"last version corral was tested with "
                f"({incus_version.text(incus_version.NEWEST_TESTED)}). Install it?",
                default=False):
            raise Abort(f"Incus {build.name} was not accepted")
        return build

    def _bootstrap(self, ctx):
        if ctx.pool["kind"] == "existing":
            raise RuntimeError("a new cluster has no existing pool; choose loop or disk")
        _check_bridge_subnet(ctx)
        ctx.host.run(["incus", "admin", "init", "--preseed"], input=render.preseed(
            member=ctx.member_name, address=ctx.member_address, pool=ctx.pool,
            bridge_cidr=BRIDGE_CIDR))

    def _enable(self, ctx):
        ctx.host.run(["incus", "config", "set", f"cluster.https_address="
                      f"{ctx.member_address}:8443"])
        ctx.host.run(["incus", "cluster", "enable", ctx.member_name])


class Bridge(Step):
    name = "bridge"

    def detect(self, ctx) -> Finding:
        networks = incus_query(ctx, "/1.0/networks?recursion=1")
        if networks is None:
            return Finding("unknown", "could not list networks")
        bridges = [n["name"] for n in networks if n.get("managed") and n.get("type") == "bridge"]
        if bridges:
            return Finding("present", f"managed bridge(s): {', '.join(bridges)}",
                           record={"bridges": bridges})
        return Finding("absent", "no managed bridge", [Action(
            f"create bridge incusbr0 ({BRIDGE_CIDR}, NAT)", lambda: self._create(ctx))])

    def _create(self, ctx):
        _check_bridge_subnet(ctx)
        ctx.host.run(["incus", "network", "create", "incusbr0", "--target", ctx.member_name])
        ctx.host.run(["incus", "network", "create", "incusbr0", f"ipv4.address={BRIDGE_CIDR}",
                      "ipv4.nat=true", "ipv6.address=none"])


class StackPool(Step):
    """The pool corral's stacks go on. A loop file's size is the operator's; corral grows it later
    and never shrinks it (ADR 0010)."""

    name = "pool"

    def detect(self, ctx) -> Finding:
        spec = ctx.pool
        pool = incus_query(ctx, f"/1.0/storage-pools/{spec['name']}?target={ctx.member_name}")
        if pool is not None:
            config = pool.get("config", {})
            if spec["kind"] == "loop":
                ctx.backing_dir_pool = self._backing(ctx)
            return Finding("present", f"{spec['name']}: {pool.get('driver')} "
                           f"{config.get('size') or config.get('source', '')}".rstrip(),
                           record={"pool": spec["name"], "driver": pool.get("driver"),
                                   "backing_dir_pool": ctx.backing_dir_pool})
        if spec["kind"] == "existing":
            return Finding("refused", f"there is no pool {spec['name']!r}")
        if spec["kind"] == "disk":
            listing = ctx.host.run(["lsblk", "-J", "-o",
                                    "NAME,PATH,TYPE,FSTYPE,MOUNTPOINTS"]).stdout
            problems = render.empty_disk(listing, spec["disk"])
            if problems:
                return Finding("refused", "; ".join(problems) + ". setup never formats a disk "
                               "that holds anything (ADR 0010)")
            describe = f"create btrfs pool {spec['name']} on {spec['disk']}"
            config = [f"source={spec['disk']}"]
        else:
            from corral_setup.sizes import parse_size
            disks = "/var/lib/incus/disks"
            free = ctx.host.free_bytes(disks if ctx.host.exists(disks) else "/var/lib/incus")
            wanted = parse_size(spec["size"])
            if wanted > free:
                return Finding("refused", f"a {spec['size']} loop file needs that much free "
                               f"space on the host filesystem, which has {free} bytes")
            describe = (f"create btrfs pool {spec['name']} on a {spec['size']} loop file "
                        f"(sparse; grows from the panel, never shrinks)")
            config = [f"size={spec['size']}"]
        actions = []
        if not ctx.host.which("mkfs.btrfs"):
            actions.append(Action("install btrfs-progs (Incus needs it for a btrfs pool)",
                                  lambda: ctx.host.apt_install(["btrfs-progs"])))
        actions.append(Action(describe, lambda: self._create(ctx, config)))
        return Finding("absent", f"no pool {spec['name']!r}", actions)

    def _create(self, ctx, config):
        name = ctx.pool["name"]
        ctx.host.run(["incus", "storage", "create", name, "btrfs", *config,
                      "--target", ctx.member_name])
        ctx.host.run(["incus", "storage", "create", name, "btrfs"])

    def _backing(self, ctx) -> str | None:
        """The dir pool on the same filesystem as the loop file, compared by st_dev: nothing in
        the API says which one it is (ADR 0010)."""
        disks = "/var/lib/incus/disks"
        if not ctx.host.exists(disks):
            return None
        pools = incus_query(ctx, "/1.0/storage-pools?recursion=1") or []
        for pool in pools:
            if pool.get("driver") != "dir":
                continue
            detail = incus_query(ctx, f"/1.0/storage-pools/{pool['name']}"
                                 f"?target={ctx.member_name}") or {}
            source = detail.get("config", {}).get("source")
            if source and ctx.host.exists(source) and \
                    ctx.host.device_of(source) == ctx.host.device_of(disks):
                return pool["name"]
        return None


class Ports(Step):
    name = "ports"

    def detect(self, ctx) -> Finding:
        listening = render.listening_ports(ctx.host.run(["ss", "-Hltn"]).stdout)
        instances = incus_query(ctx, "/1.0/instances?recursion=1&all-projects=true") or []
        proxies = render.proxy_ports(instances)
        taken = []
        for port, use in ((PANEL_PORT, "the panel"), (INGRESS_PORTS[0], "ingress HTTP"),
                          (INGRESS_PORTS[1], "ingress HTTPS")):
            if port in proxies:
                taken.append(f"{port} ({use}) is held by instance {proxies[port]}")
            elif port in listening and not (port == PANEL_PORT and self._ours(ctx)):
                taken.append(f"{port} ({use}) is held by a host process")
        if taken:
            return Finding("refused", "; ".join(taken) + ". The ports are settings "
                           "(ADR 0007, ADR 0010); setup never takes one that is in use")
        held = ", ".join(f"{p} by {n}" for p, n in sorted(proxies.items())) or "none"
        return Finding("present", f"{PANEL_PORT}, {INGRESS_PORTS[0]} and {INGRESS_PORTS[1]} "
                       f"are free (proxy ports already held: {held})")

    def _ours(self, ctx) -> bool:
        return ctx.host.run(["systemctl", "is-active", "corral.service"],
                            check=False).stdout.strip() == "active"


class Postgres(Step):
    """PostgreSQL with peer authentication: the corral OS user is the corral role, so there is no
    database password to keep."""

    name = "postgresql"

    def _psql(self, ctx, sql):
        return ctx.host.run(["runuser", "-u", "postgres", "--", "psql", "-tAc", sql],
                            check=False)

    def detect(self, ctx) -> Finding:
        if not ctx.host.which("psql") or not ctx.host.package_installed("postgresql"):
            return Finding("absent", "PostgreSQL is not installed", [
                Action("install postgresql", lambda: self._install(ctx)),
                Action("create role and database corral (peer authentication)",
                       lambda: self._create(ctx))])
        role = self._psql(ctx, "SELECT 1 FROM pg_roles WHERE rolname='corral'")
        if role.returncode != 0:
            return Finding("unknown", f"PostgreSQL did not answer: {role.stderr.strip()[-200:]}")
        database = self._psql(ctx, "SELECT 1 FROM pg_database WHERE datname='corral'")
        if role.stdout.strip() == "1" and database.stdout.strip() == "1":
            return Finding("present", "role and database corral exist")
        return Finding("absent", "no corral role or database in the existing PostgreSQL", [
            Action("create role and database corral (peer authentication)",
                   lambda: self._create(ctx))])

    def _install(self, ctx):
        ctx.host.apt_install(["postgresql"])
        ctx.installed.append("postgresql")

    def _create(self, ctx):
        if self._psql(ctx, "SELECT 1 FROM pg_roles WHERE rolname='corral'").stdout.strip() != "1":
            ctx.host.run(["runuser", "-u", "postgres", "--", "createuser", "corral"])
        if self._psql(ctx, "SELECT 1 FROM pg_database WHERE datname='corral'"
                      ).stdout.strip() != "1":
            ctx.host.run(["runuser", "-u", "postgres", "--", "createdb", "-O", "corral",
                          "corral"])


class Redis(Step):
    name = "redis"

    def detect(self, ctx) -> Finding:
        actions = []
        if not ctx.host.which("redis-server"):
            actions.append(Action("install redis-server (and stop its own TCP instance, which "
                                  "corral does not use)", lambda: self._install(ctx)))
        if not ctx.host.exists(f"{ETC}/redis.conf"):
            actions.append(Action(f"write {ETC}/redis.conf: a unix socket only corral can open",
                                  lambda: ctx.host.write(f"{ETC}/redis.conf", render.redis_conf(),
                                                         0o640, "root", "corral")))
        active = ctx.host.run(["systemctl", "is-active", "corral-redis.service"],
                              check=False).stdout.strip() == "active"
        if not active:
            actions.append(Action("enable and start corral-redis.service", lambda: ctx.host.run(
                ["systemctl", "enable", "--now", "corral-redis.service"])))
        if actions:
            return Finding("absent", "corral's Redis is not running", actions)
        return Finding("present", "corral-redis.service on /run/corral-redis/redis.sock")

    def _install(self, ctx):
        ctx.host.apt_install(["redis-server"])
        ctx.installed.append("redis-server")
        ctx.host.run(["systemctl", "disable", "--now", "redis-server.service"])


class Kerberos(Step):
    """A realm corral can administer locally (kadmin.local), or a new MIT KDC on this host
    (ADR 0011). Passwords go to kdb5_util and kadmin.local on stdin, never in argv."""

    name = "kerberos"

    def _kadmin(self, ctx, query, *, input=None, check=True):
        return ctx.host.run(["kadmin.local", "-r", ctx.realm, "-q", query], input=input,
                            check=check)

    def detect(self, ctx) -> Finding:
        host = ctx.host
        conf = host.read("/etc/krb5.conf") if host.exists("/etc/krb5.conf") else ""
        local_kdc = host.exists("/etc/krb5kdc/principal") or host.exists(
            "/var/lib/krb5kdc/principal")
        actions = []
        if not local_kdc:
            current = render.parse_ini_value(conf, "default_realm")
            if current and current != ctx.realm:
                probe = render.kerberos_probe(host.run(
                    ["kinit", "-V", f"corral-setup-probe-{secrets.token_hex(4)}@{current}"],
                    input="", check=False, timeout=30).stderr) if host.which("kinit") else \
                    "unreachable"
                if probe == "answered":
                    return Finding("refused", f"realm {current} answers, but its KDC is not on "
                                   f"this host. Joining an existing realm needs its "
                                   f"administrators (ADR 0011); it is not automated yet.")
            actions += [
                Action("install krb5-kdc and krb5-admin-server", lambda: self._install(ctx)),
                Action(f"write /etc/krb5.conf for realm {ctx.realm}"
                       + (" (the current one is kept as /etc/krb5.conf.corral-backup)"
                          if conf else ""), lambda: self._write_conf(ctx, conf)),
                Action(f"create realm {ctx.realm} with a random master key, stashed",
                       lambda: self._create_realm(ctx)),
            ]
        else:
            listed = self._kadmin(ctx, "listprincs", check=False)
            if listed.returncode != 0:
                return Finding("unknown", f"kadmin.local cannot read realm {ctx.realm}: "
                               f"{listed.stderr.strip()[-200:]}")
            principals = set(listed.stdout.split())
            if not host.exists(KADM5_ACL):
                actions.append(Action(f"write an empty {KADM5_ACL} (no remote administrators; "
                                      f"kadmind needs the file, and kpasswd needs kadmind)",
                                      lambda: host.write(KADM5_ACL, render.kadm5_acl())))
            inactive = [unit for unit in KDC_UNITS if host.run(
                ["systemctl", "is-active", unit], check=False).stdout.strip() != "active"]
            if inactive or not host.exists(KADM5_ACL):
                actions.append(Action(f"enable and (re)start {', '.join(KDC_UNITS)}",
                                      lambda: self._start(ctx)))
            if ctx.admin_principal not in principals:
                actions.append(Action(f"create principal {ctx.admin_principal}",
                                      lambda: self._add_admin(ctx)))
            if ctx.service_principal not in principals or not host.exists(KEYTAB):
                actions.append(Action(f"create {ctx.service_principal} and its keytab {KEYTAB}",
                                      lambda: self._service(ctx)))
            if not actions:
                return Finding("present", f"realm {ctx.realm}: krb5kdc and kadmind running, "
                               f"{ctx.admin_principal}, {ctx.service_principal}, keytab {KEYTAB}",
                               record={"realm": ctx.realm})
            return Finding("absent", f"realm {ctx.realm} needs {len(actions)} change(s)",
                           actions)
        actions += [Action(f"create principal {ctx.admin_principal}", lambda: self._add_admin(ctx)),
                    Action(f"create {ctx.service_principal} and its keytab {KEYTAB}",
                           lambda: self._service(ctx))]
        return Finding("absent", f"no KDC on this host for {ctx.realm}", actions)

    def _install(self, ctx):
        ctx.host.apt_install(["krb5-kdc", "krb5-admin-server", "krb5-user"], debconf=(
            f"krb5-config krb5-config/default_realm string {ctx.realm}\n"
            "krb5-config krb5-config/kerberos_servers string 127.0.0.1\n"
            "krb5-config krb5-config/admin_server string 127.0.0.1\n"
            "krb5-config krb5-config/add_servers_realm string " + ctx.realm + "\n"))
        ctx.installed.append("krb5-kdc")

    def _write_conf(self, ctx, current):
        if current and not ctx.host.exists("/etc/krb5.conf.corral-backup"):
            ctx.host.write("/etc/krb5.conf.corral-backup", current)
        ctx.host.write("/etc/krb5.conf", render.krb5_conf(ctx.realm, ctx.domain))

    def _create_realm(self, ctx):
        master = secrets.token_urlsafe(32)
        ctx.host.run(["kdb5_util", "create", "-s", "-r", ctx.realm], input=f"{master}\n{master}\n")
        if not ctx.host.exists(KADM5_ACL):
            ctx.host.write(KADM5_ACL, render.kadm5_acl())
        self._start(ctx)

    def _start(self, ctx):
        ctx.host.run(["systemctl", "enable", *KDC_UNITS])
        ctx.host.run(["systemctl", "restart", *KDC_UNITS])

    def _add_admin(self, ctx):
        pw = ctx.admin_password
        self._kadmin(ctx, f"addprinc {ctx.admin_principal}", input=f"{pw}\n{pw}\n")

    def _service(self, ctx):
        principals = set(self._kadmin(ctx, "listprincs").stdout.split())
        if ctx.service_principal not in principals:
            self._kadmin(ctx, f"addprinc -randkey {ctx.service_principal}")
        temporary = f"{KEYTAB}.new"
        if ctx.host.exists(temporary):
            os.unlink(temporary)
        self._kadmin(ctx, f"ktadd -k {temporary} {ctx.service_principal}")
        os.chmod(temporary, 0o400)
        import shutil
        shutil.chown(temporary, "corral", "corral")
        os.replace(temporary, KEYTAB)


class AdminUser(Step):
    """The first admin as a native user: in `sudo`, signing in to the host with the Kerberos
    password through pam_krb5 (ADR 0011). Its local password field is `*`, which no password
    matches, so there is one password and it lives in the KDC."""

    name = "admin-user"

    def detect(self, ctx) -> Finding:
        host = ctx.host
        user = ctx.admin_user
        exists = host.run(["id", "-u", user], check=False).returncode == 0
        groups = host.run(["id", "-nG", user], check=False).stdout.split() if exists else []
        actions = []
        if not exists:
            actions.append(Action(f"create user {user} in group sudo", lambda: host.run(
                ["useradd", "--create-home", "--shell", "/bin/bash", "--groups", "sudo",
                 "--password", "*", user])))
        elif "sudo" not in groups:
            if not ctx.console.confirm("admin_user_add_sudo", f"user {user} exists; add it to "
                                       f"group sudo?", default=True):
                return Finding("refused", f"{user} exists and is not in sudo")
            actions.append(Action(f"add {user} to group sudo", lambda: host.run(
                ["usermod", "-aG", "sudo", user])))
        if ctx.pam_krb5:
            enabled = "pam_krb5.so" in (host.read("/etc/pam.d/common-auth")
                                        if host.exists("/etc/pam.d/common-auth") else "")
            if not enabled:
                actions.append(Action("install libpam-krb5 and enable it (pam-auth-update)",
                                      lambda: self._pam(ctx)))
        if actions:
            return Finding("absent", f"admin user {user} is not set up", actions)
        return Finding("present", f"{user} exists, in sudo"
                       + (", signs in with Kerberos" if ctx.pam_krb5 else ""))

    def _pam(self, ctx):
        ctx.host.apt_install(["libpam-krb5"])
        ctx.host.run(["pam-auth-update", "--package", "--enable", "krb5"])


class Tls(Step):
    name = "tls"

    def detect(self, ctx) -> Finding:
        cert, key = f"{TLS_DIR}/panel.crt", f"{TLS_DIR}/panel.key"
        if ctx.host.exists(cert) and ctx.host.exists(key):
            return Finding("present", f"{cert} (CA {TLS_DIR}/ca.crt)")
        return Finding("absent", "no panel certificate", [Action(
            f"create a local CA and a certificate for {ctx.panel_fqdn} and {ctx.member_address}"
            f", and add the CA to this host's trust store", lambda: self._create(ctx))])

    def _create(self, ctx):
        bundle = tls.make_ca_and_server(ctx.panel_fqdn, [ctx.member_address, "127.0.0.1"])
        ctx.host.write(f"{TLS_DIR}/ca.crt", bundle["ca_cert"], 0o644)
        ctx.host.write(f"{TLS_DIR}/ca.key", bundle["ca_key"], 0o400)
        ctx.host.write(f"{TLS_DIR}/panel.crt", bundle["cert"], 0o644)
        ctx.host.write(f"{TLS_DIR}/panel.key", bundle["key"], 0o440, "root", "corral")
        ctx.host.write(PUBLIC_CA, bundle["ca_cert"])
        ctx.host.run(["update-ca-certificates"])


class Config(Step):
    """corral.env. Generated secrets are read back on a rerun, never regenerated (CLAUDE.md)."""

    name = "config"

    def wanted(self, ctx, current: dict) -> dict:
        return {
            "CORRAL_ENV": "production",
            "CORRAL_DATABASE_URL": "postgresql:///corral?host=/var/run/postgresql",
            "CORRAL_REDIS_URL": "unix:///run/corral-redis/redis.sock?db=0",
            "CORRAL_SECRET_KEY": current.get("CORRAL_SECRET_KEY") or secrets.token_urlsafe(48),
            "CORRAL_ENCRYPTION_KEY": current.get("CORRAL_ENCRYPTION_KEY")
            or base64.urlsafe_b64encode(os.urandom(32)).decode(),
            "CORRAL_KERBEROS_SERVICE": ctx.service_principal,
            "CORRAL_KERBEROS_KEYTAB": KEYTAB,
            "CORRAL_TLS_CERT": f"{TLS_DIR}/panel.crt",
            "CORRAL_TLS_KEY": f"{TLS_DIR}/panel.key",
            "CORRAL_LISTEN": f"{ctx.member_address}:{PANEL_PORT}",
            "CORRAL_LOG_LEVEL": current.get("CORRAL_LOG_LEVEL", "INFO"),
        }

    def detect(self, ctx) -> Finding:
        current = render.parse_env(ctx.host.read(ENV_FILE)) if ctx.host.exists(ENV_FILE) else {}
        wanted = self.wanted(ctx, current)
        if current == wanted:
            return Finding("present", f"{ENV_FILE} matches")
        changed = sorted(k for k in wanted if current.get(k) != wanted[k]
                         and k not in ("CORRAL_SECRET_KEY", "CORRAL_ENCRYPTION_KEY"))
        return Finding("absent", f"{ENV_FILE} {'is missing' if not current else 'differs'}", [
            Action(f"write {ENV_FILE} (0640 root:corral)"
                   + (f"; changes {', '.join(changed)}" if current and changed else ""),
                   lambda: ctx.host.write(ENV_FILE, render.corral_env(wanted), 0o640, "root",
                                          "corral"))])


class Schema(Step):
    name = "schema"

    def detect(self, ctx) -> Finding:
        current = ctx.host.run([MANAGE, "db", "current"], check=False)
        heads = ctx.host.run([MANAGE, "db", "heads"], check=False)
        if current.returncode != 0 or heads.returncode != 0:
            return Finding("unknown", f"cannot read the schema version: "
                           f"{(current.stderr or heads.stderr).strip()[-200:]}")
        head = heads.stdout.split()[0] if heads.stdout.split() else ""
        if head and head in current.stdout:
            return Finding("present", f"at {head}")
        return Finding("absent", "the database is not at the latest migration", [
            Action("apply the migrations", lambda: ctx.host.run([MANAGE, "db", "upgrade"]))])


class Register(Step):
    """Trust corral's client certificate in Incus and register the cluster. The client key is
    stored encrypted in the database, and its file is removed afterwards."""

    name = "register"

    def detect(self, ctx) -> Finding:
        shown = ctx.host.run([MANAGE, "cluster", "show"], check=False)
        if shown.returncode == 0:
            data = json.loads(shown.stdout)
            actions = []
            if ctx.backing_dir_pool and not data.get("backings", {}).get(ctx.pool["name"]):
                actions.append(Action(f"record that {ctx.pool['name']}'s file shares the "
                                      f"filesystem of dir pool {ctx.backing_dir_pool}",
                                      lambda: self._backing(ctx)))
            if ctx.host.exists(CLIENT_KEY):
                actions.append(Action(f"remove {CLIENT_KEY} (the database holds it encrypted)",
                                      lambda: os.unlink(CLIENT_KEY)))
            if not data.get("stack_pool") or not data.get("stack_network"):
                actions.append(Action(f"record where stacks go: pool {ctx.pool['name']}, "
                                      f"network {STACK_NETWORK}", lambda: self._settings(ctx)))
            if actions:
                return Finding("absent", f"cluster {data['name']} is registered; loose ends",
                               actions)
            return Finding("present", f"cluster {data['name']} registered, domain "
                           f"{data.get('domain')}", record={"cluster": data["name"]})
        if shown.returncode != 3:
            return Finding("unknown", f"corral-manage cluster show: {shown.stderr.strip()[-200:]}")
        return Finding("absent", "no cluster registered", [
            Action("create corral's Incus client certificate and trust it",
                   lambda: self._trust(ctx)),
            Action(f"register the cluster at https://{ctx.member_address}:8443 with domain "
                   f"{ctx.domain}", lambda: self._register(ctx)),
        ] + ([Action(f"record {ctx.pool['name']}'s backing dir pool {ctx.backing_dir_pool}",
                     lambda: self._backing(ctx))] if ctx.backing_dir_pool else []) + [
            Action(f"remove {CLIENT_KEY}", lambda: os.unlink(CLIENT_KEY))])

    def _trust(self, ctx):
        if not ctx.host.exists(CLIENT_KEY):
            cert, key = tls.make_client_certificate("corral")
            ctx.host.write(CLIENT_CERT, cert, 0o644)
            ctx.host.write(CLIENT_KEY, key, 0o400)
        fingerprint = tls.fingerprint(ctx.host.read(CLIENT_CERT))
        trusted = json.loads(ctx.host.run(["incus", "config", "trust", "list", "-f",
                                           "json"]).stdout)
        if not any(t.get("fingerprint") == fingerprint for t in trusted):
            ctx.host.run(["incus", "config", "trust", "add-certificate", CLIENT_CERT,
                          "--name", "corral"])

    def _register(self, ctx):
        server_cert = ctx.host.read("/var/lib/incus/cluster.crt")
        payload = {"name": ctx.member_name, "addresses": [f"https://{ctx.member_address}:8443"],
                   "server_certificate": server_cert,
                   "client_certificate": ctx.host.read(CLIENT_CERT),
                   "client_key": ctx.host.read(CLIENT_KEY), "domain": ctx.domain,
                   "stack_pool": ctx.pool["name"], "stack_network": STACK_NETWORK}
        ctx.host.run([MANAGE, "cluster", "register"], input=json.dumps(payload))

    def _settings(self, ctx):
        ctx.host.run([MANAGE, "cluster", "settings"],
                     input=json.dumps({"stack_pool": ctx.pool["name"],
                                       "stack_network": STACK_NETWORK}))

    def _backing(self, ctx):
        ctx.host.run([MANAGE, "cluster", "backing", ctx.pool["name"], ctx.member_name,
                      ctx.backing_dir_pool])


class AdminRole(Step):
    name = "admin-role"

    def detect(self, ctx) -> Finding:
        listed = ctx.host.run([MANAGE, "roles", "list"], check=False)
        if listed.returncode != 0:
            return Finding("unknown", f"corral-manage roles list: {listed.stderr.strip()[-200:]}")
        if f"{ctx.admin_principal}\tadmin" in listed.stdout.splitlines():
            return Finding("present", f"{ctx.admin_principal} is admin")
        return Finding("absent", f"{ctx.admin_principal} has no admin role", [Action(
            f"grant admin to {ctx.admin_principal}",
            lambda: ctx.host.run([MANAGE, "roles", "grant", ctx.admin_principal, "admin"]))])


class Service(Step):
    name = "service"

    def _healthy(self, ctx) -> dict | None:
        context = ssl.create_default_context(cafile=f"{TLS_DIR}/ca.crt")
        context.check_hostname = False
        url = f"https://{ctx.member_address}:{PANEL_PORT}/api/v1/health"
        try:
            with urllib.request.urlopen(url, context=context, timeout=5) as response:  # noqa: S310
                return json.loads(response.read())
        except Exception:   # noqa: BLE001 - not answering yet is the question being asked
            return None

    def _active(self, ctx, unit) -> bool:
        return ctx.host.run(["systemctl", "is-active", unit],
                            check=False).stdout.strip() == "active"

    def detect(self, ctx) -> Finding:
        stopped = [unit for unit in SERVICES if not self._active(ctx, unit)]
        health = self._healthy(ctx) if "corral.service" not in stopped else None
        if health and health.get("status") == "ok" and not stopped:
            return Finding("present", f"https://{ctx.panel_fqdn}:{PANEL_PORT} answers "
                           f"(version {health.get('version')}), and the worker runs")
        why = f"{', '.join(stopped)} not active" if stopped else "corral.service is not answering"
        return Finding("absent", why, [Action(
            f"enable and start {' and '.join(SERVICES)}, then wait for /api/v1/health",
            lambda: self._start(ctx))])

    def _start(self, ctx):
        ctx.host.run(["systemctl", "daemon-reload"])
        for unit in SERVICES:
            ctx.host.run(["systemctl", "enable", unit])
            ctx.host.run(["systemctl", "restart", unit])
        for _ in range(60):
            health = self._healthy(ctx)
            if health and health.get("status") == "ok":
                return
            time.sleep(1)


class Dns(Step):
    """The names clients need (ADR 0013). Setup never writes to a DNS server it does not manage;
    it prints the records and checks them."""

    name = "dns"

    def detect(self, ctx) -> Finding:
        missing = []
        for name in render.names(ctx.domain).values():
            result = ctx.host.run(["getent", "ahostsv4", name], check=False)
            addresses = {line.split()[0] for line in result.stdout.splitlines() if line.split()}
            if ctx.member_address not in addresses:
                missing.append(name)
        if not missing:
            return Finding("present", f"{', '.join(render.names(ctx.domain).values())} resolve "
                           f"to {ctx.member_address}")
        console = ctx.console
        console.say(f"   {', '.join(missing)} do not resolve to {ctx.member_address} here.")
        console.say("   Add these to the LAN DNS (dnsmasq syntax):")
        for line in render.dnsmasq_records(ctx.domain, ctx.realm, ctx.member_address):
            console.say(f"       {line}")
        console.say("   and make clients use that DNS (the router's DHCP DNS option).")
        if console.confirm("defer_dns", "continue now and add the records later? (the CLI "
                           "cannot sign in until they resolve)", default=False):
            return Finding("present", f"deferred: {', '.join(missing)} not resolvable yet",
                           record={"deferred": missing})
        return Finding("refused", "the DNS records are not in place yet; run setup again "
                       "once they resolve")


class Hardening(Step):
    """Opt-in (ADR 0011): only after the operator has signed in as the new user in a second
    session and run `sudo -n true`."""

    name = "root-hardening"

    def detect(self, ctx) -> Finding:
        dropin = "/etc/ssh/sshd_config.d/10-corral-no-root.conf"
        locked = ctx.host.run(["passwd", "-S", "root"], check=False).stdout.split()[1:2] == ["L"]
        if not ctx.harden_root:
            return Finding("present", "not requested (root SSH and password unchanged)")
        if ctx.host.exists(dropin) and locked:
            return Finding("present", "root cannot log in by SSH, and its password is locked")
        console = ctx.console
        console.say(f"   Before this step: open a SECOND SSH session as {ctx.admin_user}, run "
                    f"`sudo -n true` (or `sudo true` with the Kerberos password), and keep "
                    f"this session open.")
        console.say(f"   Undo later: rm {dropin}; systemctl reload ssh; passwd -u root")
        if not console.confirm("harden_root_confirmed", f"did {ctx.admin_user} sign in by SSH "
                               f"and get sudo in another session?", default=False):
            return Finding("refused", "root hardening was requested but not confirmed")
        actions = []
        if not ctx.host.exists(dropin):
            actions.append(Action(f"write {dropin} (PermitRootLogin no), check with sshd -t, "
                                  f"reload ssh", lambda: self._sshd(ctx, dropin)))
        if not locked:
            actions.append(Action("lock root's password (passwd -l root)",
                                  lambda: ctx.host.run(["passwd", "-l", "root"])))
        return Finding("absent", "root can still log in", actions)

    def _sshd(self, ctx, dropin):
        ctx.host.write(dropin, render.sshd_no_root())
        check = ctx.host.run(["sshd", "-t"], check=False)
        if check.returncode != 0:
            os.unlink(dropin)
            raise RuntimeError(f"sshd -t failed, the drop-in was removed: {check.stderr}")
        ctx.host.run(["systemctl", "reload", "ssh.service"])


ALL = [System(), Incus(), Bridge(), StackPool(), Ports(), Postgres(), Redis(), Kerberos(),
       AdminUser(), Tls(), Config(), Schema(), Register(), AdminRole(), Service(), Dns(),
       Hardening()]
