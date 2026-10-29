"""
A member's GPUs and who holds them (ADR 0018).

A VM that takes a card with `physical` takes it away from the host (vfio), so the card is that
VM's alone. Everything else shares it: containers see the host's device nodes, `native-context`
VMs draw through the host's driver, and `sriov` and `mdev` hand out the functions and profiles
the card has. A GPU device without `pci` may be on any card, so it counts as on each one.
"""

INSTANCE_TYPES = {"virtual-machine": "vm", "container": "container"}


def cards(resources: dict) -> list[dict]:
    """What /1.0/resources says of each GPU, as far as choosing one needs."""
    found = []
    for card in (resources.get("gpu") or {}).get("cards") or []:
        sriov = card.get("sriov") or {}
        found.append({
            "pci": card.get("pci_address"), "vendor": card.get("vendor"),
            "product": card.get("product"), "driver": card.get("driver"),
            "render": (card.get("drm") or {}).get("render_name"),
            "sriov": {"enabled": sriov.get("current_vfs") or 0,
                      "maximum": sriov.get("maximum_vfs") or 0} if sriov else None,
            "mdev": {name: {"available": profile.get("available") or 0,
                            "description": profile.get("description") or ""}
                     for name, profile in sorted((card.get("mdev") or {}).items())},
        })
    return found


def holders(instances: list[dict], member: str, *, skip_stack: str | None = None) -> list[dict]:
    """Every GPU device of every instance on `member`, from its expanded devices (profiles
    included). `skip_stack` leaves out a stack's own instances, which a resumed plan finds."""
    held = []
    for instance in instances:
        if instance.get("location") not in (member, None, ""):
            continue
        if skip_stack and (instance.get("config") or {}).get("user.corral.stack") == skip_stack:
            continue
        devices = instance.get("expanded_devices") or instance.get("devices") or {}
        for device, options in sorted(devices.items()):
            if options.get("type") != "gpu":
                continue
            held.append({"instance": f"{instance.get('project') or 'default'}/{instance['name']}",
                         "kind": INSTANCE_TYPES.get(instance.get("type"), "container"),
                         "device": device, "type": options.get("gputype") or "physical",
                         "pci": options.get("pci") or None, "mdev": options.get("mdev"),
                         "running": instance.get("status") == "Running"})
    return held


def _exclusive(holder: dict) -> bool:
    return holder["kind"] == "vm" and holder["type"] == "physical"


def problems(gpu: dict, kind: str, found: list[dict], held: list[dict], *, where: str) -> list[str]:
    """Why `gpu` (the manifest's field) cannot go to a new `kind` ("vm" or "container")
    instance, given the member's cards and their holders. Empty when it can."""
    card = next((c for c in found if c["pci"] == gpu["pci"]), None)
    if card is None:
        return [f"{where}: the member has no GPU at {gpu['pci']}"]
    on_card = [h for h in held if h["pci"] in (gpu["pci"], None)]
    names = ", ".join(sorted({h["instance"] for h in on_card}))
    if kind == "vm" and gpu["type"] == "physical" and on_card:
        return [f"{where}: a VM takes {gpu['pci']} whole, and {names} use(s) it"]
    holding = sorted({h["instance"] for h in on_card if _exclusive(h)})
    if holding:
        return [f"{where}: {gpu['pci']} is held whole by the VM {', '.join(holding)}"]
    if gpu["type"] == "native-context" and not card["render"]:
        return [f"{where}: {gpu['pci']} has no render node for native-context"]
    if gpu["type"] == "sriov":
        enabled = (card["sriov"] or {}).get("enabled", 0)
        given = len([h for h in on_card if h["type"] == "sriov"])
        if not enabled:
            return [f"{where}: {gpu['pci']} has no SR-IOV virtual function enabled"]
        if given >= enabled:
            return [f"{where}: all {enabled} virtual functions of {gpu['pci']} are given out "
                    f"({names})"]
    if gpu["type"] == "mdev":
        profile = card["mdev"].get(gpu["mdev"])
        if profile is None:
            offered = ", ".join(card["mdev"]) or "none"
            return [f"{where}: {gpu['pci']} offers no mdev profile {gpu['mdev']} "
                    f"(offered: {offered})"]
        # Incus creates the mdev when the VM starts, so `available` already counts the running
        # holders and not the stopped ones, which will take theirs when they start.
        stopped = len([h for h in on_card if h["type"] == "mdev" and h["mdev"] == gpu["mdev"]
                       and not h["running"]])
        if profile["available"] - stopped <= 0:
            return [f"{where}: no {gpu['mdev']} profile is left on {gpu['pci']}"]
    return []


def device(gpu: dict) -> dict:
    """The Incus device the manifest's `gpu` field renders to."""
    rendered = {"type": "gpu", "gputype": gpu["type"], "pci": gpu["pci"]}
    if gpu["type"] == "mdev":
        rendered["mdev"] = gpu["mdev"]
    if gpu["type"] == "mig":
        rendered["mig.uuid"] = gpu["mig"]
    if "gid" in gpu:
        rendered["gid"] = str(gpu["gid"])
    if "mode" in gpu:
        rendered["mode"] = gpu["mode"]
    return rendered


def observed(held: list[dict], pcis: set[str]) -> list[list]:
    """The holders a plan depends on, stable for hashing."""
    return sorted([h["instance"], h["kind"], h["device"], h["type"], h["pci"] or "",
                   h["mdev"] or "", h["running"]]
                  for h in held if h["pci"] in pcis or h["pci"] is None)
