"""
Incus's `/1.0/metrics` (Prometheus text) read into the numbers the monitor shows.

Measured 2026-10-13 on Incus 7.5.1 (lab/README.md): one call answers in about 30 ms with, for
every running instance, CPU seconds per CPU and mode, `incus_cpu_effective_total`, memory
(`MemTotal` is the limit, or the host's memory without one; usage is MemTotal - MemAvailable),
network and disk counters per device, processes and OOM kills; and for the member, each
storage pool's size and use. A stopped instance has no lines.
"""

import re

LINE = re.compile(r"^([a-zA-Z_:][a-zA-Z0-9_:]*)(?:\{(.*)\})?\s+([^\s]+)(?:\s+\d+)?$")
LABEL = re.compile(r'([a-zA-Z_][a-zA-Z0-9_]*)="((?:[^"\\]|\\.)*)"')


def parse(text: str) -> list[tuple[str, dict, float]]:
    samples = []
    for line in text.splitlines():
        if not line or line.startswith("#"):
            continue
        match = LINE.match(line.strip())
        if not match:
            continue
        name, labels, value = match.groups()
        try:
            number = float(value)
        except ValueError:
            continue
        samples.append((name, dict(LABEL.findall(labels or "")), number))
    return samples


def _instance_key(labels: dict) -> str | None:
    if "name" not in labels:
        return None
    return f"{labels.get('project', 'default')}/{labels['name']}"


def counters(text: str) -> dict:
    """Raw counters and gauges, per instance and per pool. Rates are the sampler's job."""
    instances: dict[str, dict] = {}
    pools: dict[str, dict] = {}
    for name, labels, value in parse(text):
        if name.startswith("incus_storage_pool_") and "pool" in labels:
            entry = pools.setdefault(labels["pool"], {})
            if name == "incus_storage_pool_size_bytes":
                entry["size"] = value
            elif name == "incus_storage_pool_used_bytes":
                entry["used"] = value
            continue
        key = _instance_key(labels)
        if key is None:
            continue
        entry = instances.setdefault(key, {
            "project": labels.get("project", "default"), "name": labels["name"],
            "type": labels.get("type"), "cpu_seconds": 0.0, "rx": 0.0, "tx": 0.0,
            "read": 0.0, "written": 0.0})
        device = labels.get("device", "")
        if name == "incus_cpu_seconds_total" and labels.get("mode") != "idle":
            entry["cpu_seconds"] += value
        elif name == "incus_cpu_effective_total":
            entry["cpus"] = value
        elif name == "incus_memory_MemTotal_bytes":
            entry["memory_total"] = value
        elif name == "incus_memory_MemAvailable_bytes":
            entry["memory_available"] = value
        elif name == "incus_memory_OOM_kills_total":
            entry["oom_kills"] = value
        elif name == "incus_procs_total":
            entry["processes"] = value
        elif name == "incus_network_receive_bytes_total" and device != "lo":
            entry["rx"] += value
        elif name == "incus_network_transmit_bytes_total" and device != "lo":
            entry["tx"] += value
        elif name == "incus_disk_read_bytes_total" and not device.startswith("loop"):
            entry["read"] += value
        elif name == "incus_disk_written_bytes_total" and not device.startswith("loop"):
            entry["written"] += value
    for entry in instances.values():
        total, available = entry.get("memory_total"), entry.get("memory_available")
        entry["memory_used"] = total - available if total is not None and \
            available is not None else None
    return {"instances": instances, "pools": pools}
