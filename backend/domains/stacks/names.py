"""
Names are derived, never typed (ADR 0009): instances are `<stack>-<service>` (`-a`/`-b` for a
blue-green service's slots), volumes are `<stack>-<volume>`.
"""

INSTANCE = "instance"
VOLUME = "volume"
VOLUME_DEVICE_PREFIX = "vol-"


def instance_name(stack: str, service: str, slot: str | None = None) -> str:
    return f"{stack}-{service}-{slot}" if slot else f"{stack}-{service}"


def volume_name(stack: str, volume: str) -> str:
    return f"{stack}-{volume}"


def first_slot(service: dict) -> str | None:
    """A blue-green service starts in slot `a`; the others have no slot."""
    return "a" if service.get("update") == "blue-green" else None


def derived(manifest: dict) -> set[tuple[str, str]]:
    """Every (kind, name) the stack may ever hold, both slots included: the whole set is
    checked when the stack is created, so a later swap never collides."""
    stack = manifest["metadata"]["name"]
    names = {(VOLUME, volume_name(stack, v)) for v in manifest["spec"].get("volumes") or {}}
    for name, service in manifest["spec"]["services"].items():
        if service.get("update") == "blue-green":
            names |= {(INSTANCE, instance_name(stack, name, s)) for s in ("a", "b")}
        else:
            names.add((INSTANCE, instance_name(stack, name)))
    return names
