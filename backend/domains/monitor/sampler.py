"""
The live monitor (PLAN 5.2, ADR 0016): one sampler thread in the web process reads the cluster
every INTERVAL seconds: the instances' live state (recursion=2, one list for every member) for
CPU, memory, network and processes, each member's physical interfaces and its GPUs' sensors
(gpus.py); every METRICS_EVERY readings, each member's /1.0/metrics, which Incus caches for
about 8 s, for limits, OOM kills, disk I/O and pools. It hands each sample to every open
monitor, so Incus is asked once however many pages watch. The last HISTORY samples stay in
memory for a page that opens late; nothing is stored. The thread starts with the first watcher
and stops IDLE seconds after the last one leaves.

A member that cannot be read is `unknown`, with its reason, and its instances are absent from
that sample: never zero (ADR 0005). A rate needs two readings, so the first sample has none.
"""

import logging
import time

from domains.cluster.connection import incus_for, registered_cluster
from domains.ingress.plan import ingress_stack
from domains.ingress.template import SERVICE
from domains.monitor import gpus, prometheus
from domains.monitor.broadcast import Broadcast
from domains.stacks import names
from infrastructure.database import db
from infrastructure.incus import IncusError, IncusUnreachable, disk_usage
from infrastructure.incus.ownership import STACK_KEY

log = logging.getLogger(__name__)

INTERVAL = 2.0
HISTORY = 300                 # ten minutes at two seconds
IDLE = 120.0
RESOURCES_EVERY = 5           # host memory every ten seconds
METRICS_EVERY = 4             # /1.0/metrics every eight seconds: Incus caches it about that long
NETWORKS_EVERY = 30           # which host interfaces are physical, every minute
SENSORS_EVERY = 30            # which GPU sensor files there are, and through which ingress


def _live_counters(state: dict) -> dict:
    """From an instance's live state: CPU nanoseconds, memory, bytes over every interface but
    loopback, processes, root disk."""
    rx = tx = 0
    addresses = []
    for nic, values in (state.get("network") or {}).items():
        if nic == "lo":
            continue
        counters = values.get("counters") or {}
        rx += counters.get("bytes_received") or 0
        tx += counters.get("bytes_sent") or 0
        addresses += [a.get("address") for a in values.get("addresses") or []
                      if a.get("scope") == "global" and a.get("address")]
    return {"cpu_ns": (state.get("cpu") or {}).get("usage"),
            "memory": (state.get("memory") or {}).get("usage"),
            "rx": rx, "tx": tx, "processes": state.get("processes"),
            "disk_root": disk_usage((state.get("disk") or {}).get("root")),
            "addresses": addresses}


def _rate(now: float | None, before: float | None, seconds: float) -> float | None:
    if now is None or before is None or seconds <= 0 or now < before:
        return None           # a counter that went back: the instance restarted
    return (now - before) / seconds


class Sampler(Broadcast):
    thread_name = "corral-monitor"

    def __init__(self, app, clock=time.monotonic):
        super().__init__(app)
        self.clock = clock          # for the rates; tests give their own
        self.previous: dict = {}
        self.resources: dict = {}
        self.metrics: dict = {}
        self.physical: dict = {}
        self.cards: dict = {}
        self.sensors: dict = {}
        self.ticks = 0

    def keep(self) -> int:
        return HISTORY

    def idle_after(self) -> float:
        return IDLE

    def join_timeout(self) -> float:
        return INTERVAL * 3

    def loop(self) -> None:
        while not self.idle():
            started = time.monotonic()
            try:
                sample = self.sample()
            except Exception:   # noqa: BLE001 - the loop must survive one bad reading
                log.exception("monitor sample failed")
                sample = {"at": int(time.time() * 1000), "status": "unknown",
                          "reason": "internal error; see the server log",
                          "members": {}, "instances": {}}
            finally:
                db.session.remove()     # no transaction held between readings
            self.publish(sample)
            self.stopping.wait(max(0.2, INTERVAL - (time.monotonic() - started)))

    def sample(self) -> dict:
        now = self.clock()
        at = int(time.time() * 1000)
        try:
            cluster = registered_cluster()
        except Exception as error:   # noqa: BLE001 - no cluster yet is a state, not a crash
            return {"at": at, "status": "unknown", "reason": getattr(error, "detail", str(error)),
                    "members": {}, "instances": {}}
        self.ticks += 1
        members, instances = {}, {}
        try:
            with incus_for(cluster) as incus:
                listed = incus.members()
                # One list for the whole cluster: Incus answers it whole whatever the target
                # (client.instances_with_state), so asking per member multiplies the traffic.
                located: dict[str, list] = {}
                for instance in incus.instances_with_state(incus.all_projects()):
                    located.setdefault(instance.get("location"), []).append(instance)
                for member in listed:
                    name = member.get("server_name")
                    members[name] = self._member(incus, name, member, now, instances,
                                                 located.get(name, []))
        except (IncusError, IncusUnreachable) as error:
            return {"at": at, "status": "unknown", "reason": str(error), "members": {},
                    "instances": {}}
        return {"at": at, "status": "ok", "interval": INTERVAL, "members": members,
                "instances": instances}

    def _member(self, incus, name: str, member: dict, now: float, instances: dict,
                live: list) -> dict:
        entry = {"status": "ok", "state": member.get("status")}
        try:
            scope = incus.member_scope(name)
            if self.ticks % METRICS_EVERY == 1 or name not in self.metrics:
                self.metrics[name] = prometheus.counters(incus.metrics(scope))
            raw = self.metrics[name]
            if self.ticks % RESOURCES_EVERY == 1 or name not in self.resources:
                resources = incus.resources(scope)
                self.resources[name] = {
                    "memory_total": (resources.get("memory") or {}).get("total"),
                    "memory_used": (resources.get("memory") or {}).get("used"),
                    "threads": (resources.get("cpu") or {}).get("total")}
                self.cards[name] = gpus.cards(resources)
            networks = self._host_networks(incus, name)
        except (IncusError, IncusUnreachable) as error:
            self.metrics.pop(name, None)
            self.physical.pop(name, None)
            return {"status": "unknown", "reason": str(error), "state": member.get("status")}
        entry.update(self.resources[name])
        entry["pools"] = raw["pools"]
        cores, known_cpu, running = 0.0, True, 0
        for instance in live:
            state = instance.get("state") or {}
            if instance.get("status") != "Running" or not state:
                continue
            running += 1
            key = f"{instance.get('project') or 'default'}/{instance['name']}"
            fresh = _live_counters(state)
            cached = raw["instances"].get(key, {})
            before = self.previous.get(("instance", key))
            seconds = now - before["at"] if before else 0
            cpu_ns = _rate(fresh["cpu_ns"], before and before["cpu_ns"], seconds)
            cpu = cpu_ns / 1e9 if cpu_ns is not None else None
            if cpu is None:
                known_cpu = False
            else:
                cores += cpu
            instances[key] = {
                "project": instance.get("project") or "default", "name": instance["name"],
                "member": name, "type": instance.get("type"), "cpu": cpu,
                "cpus": cached.get("cpus"), "memory_used": fresh["memory"],
                "memory_total": cached.get("memory_total"),
                "processes": fresh["processes"], "oom_kills": cached.get("oom_kills"),
                "disk_root": fresh["disk_root"], "addresses": fresh["addresses"],
                "rx": _rate(fresh["rx"], before and before["rx"], seconds),
                "tx": _rate(fresh["tx"], before and before["tx"], seconds),
                "read": self._cached_rate(key, "read", cached.get("read"), now),
                "written": self._cached_rate(key, "written", cached.get("written"), now),
            }
            self.previous[("instance", key)] = {"at": now, **fresh}
        entry["running"] = running
        entry["instances_cpu"] = cores if known_cpu else None
        entry["network"] = {}
        for iface, totals in networks.items():
            before = self.previous.get(("iface", name, iface))
            seconds = now - before["at"] if before else 0
            entry["network"][iface] = {
                "rx": _rate(totals["rx"], before and before["rx"], seconds),
                "tx": _rate(totals["tx"], before and before["tx"], seconds)}
            self.previous[("iface", name, iface)] = {"at": now, **totals}
        entry["gpus"] = self._gpus(incus, name, live, now)
        return entry

    def _gpus(self, incus, member: str, live: list, now: float) -> list:
        """Each GPU's sensors, read through the member's ingress instance (gpus.py). Without a
        running ingress every figure is unknown, with the reason."""
        cards = self.cards.get(member) or []
        if not cards:
            return []
        if self.ticks % SENSORS_EVERY == 1 or member not in self.sensors:
            self.sensors[member] = self._find_sensors(incus, member, cards)
        found = self.sensors[member]
        if isinstance(found, str):
            return [gpus.blank(card, found) for card in cards]
        project, instance, stack_id = found["via"]
        running = any((i.get("project") or "default") == project and i.get("name") == instance
                      and i.get("status") == "Running"
                      and (i.get("config") or {}).get(STACK_KEY) == stack_id for i in live)
        if not running:
            self.sensors.pop(member, None)
            return [gpus.blank(card, f"the ingress {instance} is not running, and the "
                                     "sensors are read through it") for card in cards]
        scope = incus.scope(project, target=member)
        out = []
        for card in cards:
            sensors = found["cards"].get(card["pci"])
            if isinstance(sensors, str) or sensors is None:
                out.append(gpus.blank(card, sensors or "not found at the last look"))
                continue
            if not sensors["live"] and not any(v is not None for v in sensors["fixed"].values()):
                out.append(gpus.blank(card, f"its driver ({card['driver'] or 'none'}) publishes "
                                            "no sensor in sysfs"))
                continue
            try:
                values = gpus.reading(lambda path: incus.read_pseudo_file(scope, instance, path),
                                      sensors)
            except (IncusError, IncusUnreachable) as error:
                out.append(gpus.blank(card, str(error)))
                continue
            mark = ("gpu", member, card["pci"])
            energy = values.pop("energy", None)
            if "energy" in sensors["live"]:
                before = self.previous.get(mark)
                values["power"] = _rate(energy, before and before["energy"],
                                        now - before["at"] if before else 0)
                self.previous[mark] = {"at": now, "energy": energy}
            entry = {**gpus.blank(card, ""), **sensors["fixed"], **values, "status": "ok"}
            del entry["reason"]
            out.append(entry)
        return out

    def _find_sensors(self, incus, member: str, cards: list) -> dict | str:
        """Which ingress the sensors are read through, and each card's sensor files; or why
        they cannot be read."""
        stack = ingress_stack(member)
        if stack is None:
            return "no ingress on the member, and the sensors are read through it"
        instance = names.instance_name(stack.name, SERVICE)
        scope = incus.scope(stack.project, target=member)
        found = {"via": (stack.project, instance, stack.id), "cards": {}}
        for card in cards:
            try:
                found["cards"][card["pci"]] = gpus.discover(
                    lambda path: incus.read_pseudo_file(scope, instance, path), card)
            except (IncusError, IncusUnreachable) as error:
                found["cards"][card["pci"]] = str(error)
        return found

    def _cached_rate(self, key: str, field: str, value: float | None, now: float) -> float | None:
        """A rate from a /1.0/metrics counter, which Incus refreshes about every 8 s: computed
        between two readings that differ, and held until the next change, so a cached reading
        never shows as zero followed by a burst."""
        mark = ("cached", key, field)
        held = self.previous.get(mark)
        if value is None:
            return None
        if held is None:
            self.previous[mark] = {"value": value, "at": now, "rate": None}
            return None
        if value != held["value"]:
            rate = _rate(value, held["value"], now - held["at"])
            self.previous[mark] = {"value": value, "at": now, "rate": rate}
            return rate
        return held["rate"]

    def _host_networks(self, incus, member: str) -> dict:
        """The member's physical interfaces' byte counters (not bridges or loopback). Which
        interfaces those are is read once a minute: the network list with recursion costs about
        200 kB on the wire per call (measured 2026-10-13), its state calls about 16 kB."""
        scope = incus.scope("default", target=member)
        if self.ticks % NETWORKS_EVERY == 1 or member not in self.physical:
            self.physical[member] = [
                network["name"] for network in incus.networks(scope)
                if network.get("type") == "physical" and not network.get("managed")]
        found = {}
        for name in self.physical[member]:
            state = incus.network_state(scope, name)
            counters = state.get("counters") or {}
            if state.get("state") == "up":
                found[name] = {"rx": counters.get("bytes_received"),
                               "tx": counters.get("bytes_sent")}
        return found


_SAMPLER_KEY = "corral_monitor"


def sampler(app) -> Sampler:
    """The app's one sampler. `app` may be `current_app`: the thread needs the real object."""
    app = getattr(app, "_get_current_object", lambda: app)()
    if _SAMPLER_KEY not in app.extensions:
        app.extensions[_SAMPLER_KEY] = Sampler(app)
    return app.extensions[_SAMPLER_KEY]
