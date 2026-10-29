"""
Pinned bridge addresses (docs/manifest.md, `${services.<name>.ipv4}`): a proxy device with
`nat=true` needs its instance's eth0 to have a fixed `ipv4.address` (ADR 0007, ADR 0014).

The address is picked when the instance is planned, from the top of the bridge's subnet down,
skipping every address the bridge has leased or reserved and every address pinned on any
instance in any project. Once the instance exists, its device is the record: a later plan reads
the pin back from Incus and never picks again.
"""

import ipaddress

from domains.stacks import interpolation
from domains.stacks.observe import pinned_address


def pinned_services(manifest: dict) -> set[str]:
    """Services that some string in the manifest names as `${services.<name>.ipv4}`."""
    wanted = set()

    def walk(value):
        if isinstance(value, str):
            for expression in interpolation.expressions(value):
                match = interpolation.SERVICE.match(expression)
                if match and match.group(3) == "ipv4":
                    wanted.add(match.group(1))
        elif isinstance(value, dict):
            for item in value.values():
                walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)

    walk(manifest["spec"]["services"])
    return wanted


def used(leases: list[dict], instances: list[dict]) -> set[str]:
    taken = {lease.get("address") for lease in leases if lease.get("address")}
    taken |= {pinned_address(i) for i in instances if pinned_address(i)}
    return {a for a in taken if a}


def allocate(subnet: str, taken: set[str], count: int) -> list[str]:
    """`count` free addresses from the top of `subnet` (the bridge's `ipv4.address`, such as
    10.97.0.1/24), highest first. Raises ValueError when the subnet is unusable or full."""
    interface = ipaddress.ip_interface(subnet)
    if interface.version != 4:
        raise ValueError(f"{subnet} is not an IPv4 subnet")
    skip = taken | {str(interface.ip)}
    picked = []
    for host in reversed(list(interface.network.hosts())):
        if str(host) not in skip:
            picked.append(str(host))
            if len(picked) == count:
                return picked
    raise ValueError(f"no free address left in {interface.network}")
