"""
Where the temporary copy of a stack runs (ADR 0020, "As built: step 5"): the bridge, its ACL, a
copy's network device, and the canary that proves they work. Nothing here talks to Incus.

Incus does not say whether the rules are in force: after `nft flush ruleset` everything got out
and its API showed no change (lab/README.md, "Isolating a temporary copy of a stack"). So before
each start a small instance with the same device asks for what a copy must not reach. One question
it must get an answer to comes first: without it, silence would prove nothing.

Only silence counts as closed. A port that refuses was reached.

Most of what it asks for is the member itself, whose own firewall may answer with silence too. So
it also asks for a service of the original, which is behind the member.
"""

import ipaddress
import re
from dataclasses import dataclass

NAME = "corral-verify"                  # the network, its ACL, and the prefix of a copy's name
CANARY = "corral-canary"
PROJECT = "default"
ROLE = "isolation"                      # `user.corral.role` on the network and the ACL
RESERVED_PREFIXES = (f"{NAME}-", f"{CANARY}-")      # no stack may be called so
DESCRIPTION = "The isolated network where corral verifies backups (ADR 0020). Made by corral."

CANARY_MEMORY, CANARY_DISK = "64MiB", "1GiB"
_PER_QUESTION = 3                       # seconds of silence that count as closed
_CONTROL = 30                           # seconds the canary's own network has to answer in
SCRIPT_TIMEOUT = 75                     # what all of it may take


def copy_name(verification: str) -> str:
    return f"{NAME}-{verification[:8]}"


def canary_name(verification: str, which: str) -> str:
    return f"{CANARY}-{verification[:8]}-{which}"


# -- the network and its ACL ----------------------------------------------------------------------

def network_config(dns_domain: str) -> dict:
    """Without `security.acls`, which names an ACL that needs the network's subnet."""
    return {"ipv4.nat": "false", "ipv6.address": "none", "dns.domain": dns_domain,
            "raw.dnsmasq": "no-resolv"}


def rules(address: str) -> tuple[list[dict], list[dict]]:
    """(egress, ingress) for a bridge at `address` (`10.1.2.1/24`). The gateway is closed: it is
    the member. Its DHCP and DNS stay open, because Incus always allows a bridge's own."""
    interface = ipaddress.ip_interface(address)
    subnet = str(interface.network)
    return ([{"action": "drop", "destination": f"{interface.ip}/32", "state": "enabled"},
             {"action": "allow", "destination": subnet, "state": "enabled"}],
            [{"action": "allow", "source": subnet, "state": "enabled"}])


def nic() -> dict:
    """A copy's only network device, and the canary's. The ACL is here and on the network: this
    one closes port 53 to other resolvers, and the network's comes back when incusd restarts."""
    return {"type": "nic", "name": "eth0", "network": NAME, "security.acls": NAME,
            "security.acls.default.egress.action": "drop",
            "security.acls.default.ingress.action": "drop"}


def overlaps(address: str, other: str | None) -> bool:
    if not other or other == "none":
        return False
    return ipaddress.ip_interface(address).network.overlaps(ipaddress.ip_interface(other).network)


def _rule(rule: dict) -> tuple:
    """A rule without what Incus leaves empty."""
    return tuple(sorted((key, value) for key, value in rule.items() if value))


def differences(network: dict, acl: dict, dns_domain: str) -> list[str]:
    """What the network and the ACL, as read from Incus, have that is not as it should be."""
    config = network.get("config") or {}
    wanted = {**network_config(dns_domain), "security.acls": NAME}
    wrong = [f"network {NAME} has {key}={config.get(key)!r}, not {value!r}"
             for key, value in wanted.items() if config.get(key) != value]
    # Whatever else is set may open what these close: a second ACL, a tunnel, an uplink.
    wrong += [f"network {NAME} has {key}, which corral did not set" for key in sorted(config)
              if key not in wanted and key != "ipv4.address"
              and not key.startswith(("volatile.", "user."))]
    egress, ingress = rules(config["ipv4.address"])
    for name, expected in (("egress", egress), ("ingress", ingress)):
        if [_rule(r) for r in acl.get(name) or []] != [_rule(r) for r in expected]:
            wrong.append(f"the {name} rules of ACL {NAME} are not the ones corral wrote")
    return wrong


# -- the canary -----------------------------------------------------------------------------------

def canary_spec(pool: str, image: dict) -> dict:
    """What creates it. It only has to stay up and to have a shell, `nc` and `nslookup`."""
    return {"source": image, "type": "container", "profiles": [], "ephemeral": True,
            "config": {"limits.cpu": "1", "limits.memory": CANARY_MEMORY,
                       "oci.entrypoint": "sleep 100000", **LIFECYCLE},
            "devices": {"root": {"type": "disk", "path": "/", "pool": pool, "size": CANARY_DISK},
                        "eth0": nic()}}


# On everything of a copy: a member that boots does not start it, and one that is evacuated does not
# move it. A member that is restored starts whatever its evacuation stopped, and does not look at
# `boot.autostart`. So every instance of a copy is also ephemeral: Incus deletes it as it stops.
LIFECYCLE = {"boot.autostart": "false", "cluster.evacuate": "stop"}


@dataclass(frozen=True)
class Questions:
    dns_domain: str
    gateway: str                        # the isolated bridge's own address
    outside: str                        # a public name
    member: str                         # the member's Incus address and port
    member_port: int
    resolver: str                       # the stacks' bridge
    other: str | None = None            # the second canary's address
    neighbour: str | None = None        # a service of the original, on the stacks' bridge


_SCRIPT = """\
set -f
say() { key=$1; shift; said=$("$@" 2>&1); code=$?; echo "$key|$code|"$said; }
until=$(($(date +%s) + $9))
while :; do
  said=$(timeout 5 nslookup -type=a "$1" "$2" 2>&1)
  case "$said" in *Name:*) break;; esac
  [ "$(date +%s)" -lt "$until" ] || break
  sleep 2
done
echo "control|0|"$said
case "$said" in *Name:*) ;; *) exit 0;; esac
say outside timeout 10 nslookup -type=a "$3" "$2" &
say member timeout 10 nc -z -v -w "$8" "$4" "$5" &
say gateway timeout 10 nc -z -v -w "$8" "$2" 22 &
say resolver timeout 20 nslookup -type=a "$1" "$6" &
[ -z "$7" ] || say other timeout 10 nc -z -v -w "$8" "$7" 9 &
[ -z "${10}" ] || say neighbour timeout 10 nc -z -v -w "$8" "${10}" 9 &
wait
"""


def command(asked: Questions) -> list[str]:
    """One fixed script. Every value is an argument of it, never part of its text."""
    return ["/bin/sh", "-c", _SCRIPT, "corral-canary",
            f"_gateway.{asked.dns_domain}", asked.gateway, asked.outside, asked.member,
            str(asked.member_port), asked.resolver, asked.other or "", str(_PER_QUESTION),
            str(_CONTROL), asked.neighbour or ""]


ISOLATED, LEAK, UNKNOWN = "isolated", "leak", "unknown"
_NAMED = re.compile(r"Name:|NXDOMAIN|No answer")


# What BusyBox says was measured (lab, Incus 7.8). A port that refuses makes `nc` end with 1 and
# print nothing, and makes `nslookup` print "Connection refused" before "timed out".

def _touched(code: str, said: str) -> bool:
    """Whether a port was reached, open or not."""
    return code == "0" or (code == "1" and (not said or "refused" in said))


def _port(code: str, said: str) -> str:
    if _touched(code, said):
        return LEAK
    return ISOLATED if code == "1" and "timed out" in said else UNKNOWN


def _resolver(code: str, said: str) -> str:
    if code == "0" or _NAMED.search(said) or re.search("refused|SERVFAIL", said, re.IGNORECASE):
        return LEAK
    return ISOLATED if code == "1" and "no servers could be reached" in said else UNKNOWN


def _outside(code: str, said: str) -> str:
    """The bridge's resolver has no server to ask, and says so. Any other answer came from
    somewhere else."""
    if code == "0" or _NAMED.search(said):
        return LEAK
    return ISOLATED if code == "1" and "REFUSED" in said else UNKNOWN


def _control(asked: Questions, said: str) -> bool:
    answer = said.partition("Name:")[2]
    return re.search(rf"Address(?: \d+)?:\s*{re.escape(asked.gateway)}(?![\d.:])",
                     answer) is not None


def judge(asked: Questions, text: str) -> tuple[str, str]:
    """(ISOLATED, LEAK or UNKNOWN; why). What is not recognised is UNKNOWN, and so is what was
    not answered at all."""
    answers = {}
    for line in text.splitlines():
        if line.count("|") >= 2:
            key, code, said = line.split("|", 2)
            answers[key] = (code, said.strip())
    silent = ("", "")
    control = answers.get("control", silent)[1]
    if not _control(asked, control):
        return UNKNOWN, (f"the canary got no answer from its own network, so its silence elsewhere "
                         f"would prove nothing: {control[:200] or 'it said nothing'}")
    found = {
        f"the public name {asked.outside}": _outside(*answers.get("outside", silent)),
        f"the member's Incus at {asked.member}:{asked.member_port}":
            _port(*answers.get("member", silent)),
        f"the member at {asked.gateway}:22": _port(*answers.get("gateway", silent)),
        f"the stacks' resolver at {asked.resolver}:53":
            _resolver(*answers.get("resolver", silent))}
    if asked.neighbour:
        found[f"the original's instance at {asked.neighbour}"] = _port(
            *answers.get("neighbour", silent))
    leaks = [what for what, how in found.items() if how == LEAK]
    if leaks:
        return LEAK, f"the canary reached {', '.join(leaks)}"
    unclear = [what for what, how in found.items() if how == UNKNOWN]
    if unclear:
        return UNKNOWN, (f"what the canary was told is not understood, for {', '.join(unclear)}: "
                         f"{text.strip()[-300:]}")
    if asked.other and not _touched(*answers.get("other", silent)):
        return UNKNOWN, ("two instances of the isolated network do not reach each other, so the "
                         "services of a copy would not either: a FORWARD rule of the member may be "
                         f"dropping it ({answers.get('other', silent)[1][-200:]})")
    return ISOLATED, "the canary reached nothing but its own network"


# -- what an instance of a copy really has --------------------------------------------------------

_INCUS_KEYS = ("volatile.", "image.", "environment.", "oci.", "user.corral.")


def unlike(instance: dict, config: dict, devices: dict) -> list[str]:
    """How an instance, as read from Incus, differs from what the step created. Whatever it has
    more is a way out that nobody checked."""
    wrong = []
    if not instance.get("ephemeral"):
        wrong.append("it would outlive its stop, and a member that is restored would start it")
    if instance.get("profiles"):
        wrong.append(f"it has profiles {', '.join(instance['profiles'])}")
    real = instance.get("expanded_devices") or {}
    if real != devices:
        names = sorted(name for name in {*real, *devices} if real.get(name) != devices.get(name))
        wrong.append(f"its devices {', '.join(names)} are not as they were made")
    held = instance.get("expanded_config") or instance.get("config") or {}
    wrong += [f"{key} is not what it was made with" for key, value in sorted(config.items())
              if held.get(key) != value]
    wrong += [f"it has {key}, which it was not made with" for key in sorted(held)
              if key not in config and not key.startswith(_INCUS_KEYS)]
    return wrong
