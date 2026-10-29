# ADR 0016

The live monitor reads Incus once per interval in the web process, and streams the samples to
every open page. Nothing is stored yet.

## Context

The operator wants to watch the cluster, its members and each instance in real time (PLAN 5.2,
asked for on 2026-10-13). Incus serves Prometheus text at `/1.0/metrics`. One call answered in
about 30 ms on the lab, with CPU seconds, memory, network, disk I/O, processes and OOM kills for
every running instance, and the size and use of each storage pool. The member's memory and CPU
threads come from `/1.0/resources`, and its interfaces' byte counters from
`/1.0/networks/<name>/state`. Incus does not report the host's own CPU use.

## Decision

- **One sampler per web process**, a thread started by the first watcher and stopped two minutes
  after the last one leaves. Every two seconds it reads, for each member:
  - the instances' live state, in one `/1.0/instances?recursion=2` call, for CPU, memory,
    network, processes and root disk. **`/1.0/metrics` is cached by Incus for about 8 s**
    (measured): read every 2 s, a burning core showed as flat counters and then a burst;
  - `/1.0/metrics`, for what changes slowly (limits, OOM kills, pools) and for disk I/O. The
    I/O rate is computed between two readings that differ, and held until the next change;
  - the physical interfaces' counters, which are live;
  - `/1.0/resources`, every five samples.

  Ten minutes of samples stay in memory. However many pages are open, Incus is asked once per
  interval. gunicorn runs one worker (ADR 0003), so there is one sampler.
- **Rates come from two readings**, so a sample's first reading has none. A counter that goes
  back (a restarted instance) gives no rate for that step, rather than a negative one or zero.
- **"CPU de las instancias"** is the sum of the running instances' CPU, in cores, set against
  the member's threads. It is labelled as what it is, because the host's own CPU is not
  reported.
- **Unknown stays unknown.** A member whose metrics could not be read is `unknown`, with the
  reason, and its instances are absent from that sample. A chart draws a gap there, never a zero
  (ADR 0005). A stopped instance has no metrics, and the panel says so.
- **The stream** is a websocket, `/api/v1/monitor/stream`: the history first, then each sample.
  Viewers may watch, and the handshake's `Origin` must be the panel's own. `GET /api/v1/monitor`
  answers the same history without a socket.
- **History beyond ten minutes is PLAN 5.2's stored sweep**, still to do. This ADR does not
  decide where it is kept.

## Consequences

- The monitor costs nothing while nobody watches. While someone does, it costs one
  `recursion=2` and one `/1.0/metrics` per member every 2 s (about 100 ms on the LAN server).
- The sampler ends each reading's database transaction. One left open held a lock that a
  TRUNCATE waited two minutes for.
- Restarting `corral.service` loses the ten minutes in memory.
- In `control` mode (ADR 0010), the same calls reach every member over 8443. Nothing here
  assumes corral runs on a member.

## As built: Incus's events (2026-10-13)

The same pattern carries Incus's lifecycle events (`domains/monitor/events.py`): one listener on
`/1.0/events?type=lifecycle&all-projects=true` in the web process, the last 200 events in
memory, and `/api/v1/events/stream` to the panel. The sampler and the listener share their
watchers, history and thread (`domains/monitor/broadcast.py`).

- **It shows changes made outside corral.** Each event names who asked: `corral`, a trusted
  certificate by its name, or a local user (`root` over the unix socket).
- **A gap is said, never hidden.** Incus does not resend what happened while nobody listened, so
  each connection and each loss is an item of its own, and a page that sees one reads again.
- **An event's `context` is dropped**, except a snapshot's name, an old name and a console's
  type: `instance-exec` carries the command line.
- Not yet measured on a lab: whether one member's stream carries every member's events in a
  cluster of more than one.
