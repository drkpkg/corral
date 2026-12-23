# Lab

The phase 0 measurements (PLAN.md), the scripts and preseeds that produced them, and how to
rebuild the lab. Each result is also written into the ADR it confirms or changes.

## The lab

Two VMs in their own project, `corral-lab`, on the LAN server, built by `lab/rebuild.sh [remote]`.
They share the default project's profile and images, so the project holds nothing else, and deleting
it removes the whole lab. `corral-lab-1` has 4 CPU, 8 GiB and a 40 GiB root; `corral-lab-2` has 2 CPU,
4 GiB and a 20 GiB root. Each has an empty 30 GiB block volume, which shows up as `/dev/sdb`.

For the measurements below, Incus 7.5.1 comes from the Zabbly stable repository
(`1:7.5.1-ubuntu26.04-202610120541`), the same version as the server. Ubuntu 26.04's own archive has
6.0.5. The pool was btrfs on `/dev/sdb`, not on a loop file.

- `images:ubuntu/26.04/cloud` build `20261012_07:42` reboot-looped about 7 s into every boot
  (root still read-only, cloud-init killed by signal 15). The plain `images:ubuntu/26.04` build
  booted fine. Use the plain image, or pin a cloud build that is known to boot.

## Results (2026-10-12, Incus 7.5.1, Ubuntu 26.04.1, kernel 7.0.0-38)

| # | Question | Result | ADR |
| --- | --- | --- | --- |
| 0.1 | Bootstrap a cluster of one from a preseed | `preseed-bootstrap.yaml`, 2.5 s. A preseed that fails validation leaves nothing behind: no config, pool or bridge. | 0001 |
| 0.4 | OCI image through the REST API with `?target=` | `oci-launch.sh`. `postgres:16`: 20.6 s cold and 6.8 s cached (21.9 s cold on the second VM). The image is kept in the member's store (153 MiB). `image.id` keeps `library/postgres:16`. `pg_isready` passes 2 to 6 s after the launch operation succeeds. Whether every member pulls it needs a second member, and is still open. | 0008, 0012 |
| 0.6 | Volume usage on btrfs: API against `du` | The API reports physical usage: a reflinked copy shows in `du` (600 MB) and only once in the API (300 MB). The 1 GiB quota is enforced (`EDQUOT`). `df` inside the instance shows the whole pool, not the quota. A root volume reports only its change from the image, and `total: 0` when the profile sets no size. On a `dir` pool, the API returns `total` and no `used`. | 0008 |
| 0.7 | Find an operation after the waiting client disconnects | `op-reconnect.sh`. A new process finds the running operation, and waiting again returns its result. **A finished operation is gone after 5 to 8 s** (404). Restarting `incusd` mid-operation drops it (404), and nothing is left: no instance, image or subvolume. | 0002, 0005 |
| 0.9 | `cluster enable` with instances running | Instances keep running: same PIDs, 41 one-second ticks with no gap, 0 % ping loss. It is refused with a wildcard `core.https_address` until `cluster.https_address` is set. **The API then presents a new certificate** (`cluster.crt`), so every client has to trust it again. dnsmasq on the bridge restarts. | 0010 |
| 0.10 | Rename an instance and its attached volume | Both are refused while the instance runs. Stopped: the volume rename updates the device's `source` by itself, with no detach. Timings: stop 0.9 s, **volume rename 30.2 s** (twice; it holds one small file, so this looks like a fixed wait), instance rename 0.1 s, start to exec 0.3 to 1.4 s. The address is kept (same MAC). | 0012 |
| extra | Loop-backed btrfs pool: create with a size, grow, shrink | `loop-pool-grow.sh`. The pool is created pending with `?target=`, then cluster-wide. The file is `/var/lib/incus/disks/<pool>.img`, and it is sparse (a 20 GiB pool used 480 MB on disk). Growing 10 to 20 GiB took 92 ms, with an instance writing and no gap. A shrink is refused ("Pool cannot be shrunk"). `size` is member-specific, so it needs `?target=`. | 0010 |
| extra | How dnsmasq picks up records (2.91; the LAN server runs 2.90) | `dnsmasq-reload.sh`. One file per name in `hostsdir`: adding, changing, emptying or deleting it takes effect within 1 s, with no signal, and gives a PTR too. `address=` (wildcard), `host-record=` and `srv-host=` in a `conf-dir` need a restart; SIGHUP does not load them. `--test` returns 1 on a broken file. A restart answers again after 41 ms, with an empty cache. | 0013 |
| 1.3 | What the Incus client depends on | `incus-api-probe.py`. DELETE ignores `If-Match` (an instance and a volume were deleted with a stale ETag); PATCH returns 412. `wait?timeout=0` on a running operation: HTTP 200, `Success` envelope, `metadata.status: Running`. Unknown project: instance list `[]` with 200, instance "not found", create "Project not found". Unknown target: ignored by the instance list, 404 on the volume list. The server certificate names only `corral-lab-2`, 127.0.0.1 and ::1. | 0002, 0009 |
| 1.4 | What capacity can be read | `record-cluster-fixtures.py`. A pool's `size` and `source` show only with `?target=`. Loop pool: `source` is `/var/lib/incus/disks/<pool>.img` and `size` is set. Disk pool: `volatile.initial_source: /dev/sdb`. Dir pool: a path, and no image volumes. Image volumes have no state (400 "Invalid storage volume type"). A custom volume without a quota on btrfs: `usage: {total: 0}`, no `used`. A shrink returns 500 "Pool cannot be shrunk"; `size` without `?target=` returns 400 "cluster member specific". | 0008, 0010 |
| extra | What a `restricted` client certificate can do | It reads `environment.*` (secrets included) **and writes**: a PATCH succeeded. Restricted limits projects, not verbs. A `metrics` certificate gets `/1.0/metrics` (200) and 403 on instances, both read and write. | 0002 |

| 2 | A stack through the CLI, from the `.deb` (`check-stacks.sh`, `stacks/lab-shop.yaml`) | Without its provided secret, the plan is refused and names the secret. After `corral secret set`, the apply took 61 s with every image cold: postgres:16 created in 15.5 s, debian/13 in 15.9 s, nginx:1.27 in 9.5 s. **An OCI container takes about 5.3 s to start** (debian/13: 0.3 s). The ready probes passed: exec after 6.4 s, http after 2.1 s. A file pushed into a stopped OCI container is in place at the start, with its mode. The second plan was empty. The delete took 3.3 s and left nothing carrying the stack's key. | 0005, 0014 |
| 2 | The worker is SIGKILLed while a step waits on an Incus create | The old design blocked the resume: RQ kept the dead job `started`, and the operation's lock had 2860 s to live. With a 30 s lock renewed every 10 s, a resume right after the kill is refused ("Being run"). The restarted worker resumed the operation 35 s after it started. The create had finished in Incus without a client: its operation had vanished, and the step settled as "already there". The operation completed 81 s after the kill. | 0002, 0014 |
| 2 | Files, exec and state through the client (`test_lab.py`) | `profiles: []` gives an instance no profile. A file pushed before the start keeps its mode (0640). exec returns its exit code in `metadata.return` (0, 1). **A missing command is an operation `Failure`** ("Command not found", return 127). The address appears in `network.eth0.addresses` once the instance is running. | 0014 |

| 4 | An OCI caddy on the bridge, by hand | The container's resolver is the bridge (`nameserver 10.97.0.1`, `domain incus`), and `reverse_proxy <instance>.incus:80` reached nginx by name. A Caddyfile pushed into the stopped container was in place at the start. `caddy validate` exits 1 on a broken route file, and `incus file delete` takes the file out. The member reaches its own `nat=true` proxy on its LAN address. **With `https_port 9443`, caddy's automatic HTTP redirect went to `https://host/`, without the port.** A static lease shows up in `/1.0/networks/<n>/leases` as `type: static`. | 0007 |
| 4 | The ingress and a route through the CLI (`check-ingress.sh`) | A route is refused until the ingress exists. The ingress (caddy:2, pinned `.254`) applied in 10.5 s, and `hello` with its route in another 10.5 s, its check included. From the member, curl trusting only the ingress CA's root got the page at `https://hello.lab.corral.test:9443/`, and `http://…:9080/x?y=1` answered 308 to `https://hello.lab.corral.test:9443/x?y=1`. The second plan was empty. The ingress delete was refused while it served the route. The stack delete removed the route file first, and the ingress delete then left nothing. | 0007, 0014 |

| ADR 0015 | A hand-made container managed through the API (`check-instances.sh`) | Stop 0.98 s, start 0.29 s, restart 1.36 s. **A config PUT without the `volatile.*` keys is refused** ("Volatile idmap keys can't be deleted by the user"): they go back as read. A restore brought back the snapshot's disk (a file written after it was gone). The console log is the container's init output. The terminal through corral's websocket: `stty size` showed the requested 40×132, a command's output came back, and a cross-origin handshake was closed with 4403. **When the shell exits, Incus sends an empty frame and keeps the data stream open**: the session now ends on that frame, and the exec's operation is the backstop. A session left hanging had kept the next handshake from completing. Two terminals and an API request ran at the same time. In a browser, xterm.js gave a root shell and showed "the shell ended" on `exit`. | 0002, 0015 |

| 5.2 | What Incus reports for a live monitor | `/1.0/metrics` answers in about 30 ms: CPU seconds per CPU and mode, memory (MemTotal is the limit, or the host's memory without one), network and disk counters, processes, OOM kills, and each pool's size and use. **Incus caches it for about 8 s**: read every 2 s, a burning CPU's counter stayed flat for three readings and then jumped. `/1.0/instances?recursion=2` is fresh on every call (+2.1 CPU-seconds per 2 s for one burning core), in 45-73 ms on the lab and 111 ms on the LAN server over the LAN. `/1.0/networks/<n>/state` counters are live. `/1.0/resources` gives the host's memory and threads; nothing gives the host's own CPU use. | 0016 |
| 5.2 | The live monitor's stream (`check-monitor.sh`) | With one container burning a core: it showed 1.00 of its 2 CPUs, and the member 1.00 of 4 threads, from the second sample on. The first sample has no rates. The browser's Monitor page drew the same, live. | 0016 |

| 1.4.5 | A bare VM joins through corral's join script | `corral-lab-2` joined `corral-lab-1` in 62 s, install included: `ONLINE`, `database-standby`, both https addresses set to its own, the loop pool at the size given. A join token is a running `token` operation (3 h); a second one for the same name cancels the first; a name already in the cluster gets 500. Every refusal changed nothing. | 0001 |

| extra | A custom volume's state across members (gb's `node01` and `Rocket`, Incus 7.5.1, 2026-11-04) | `GET /1.0/storage-pools/<p>/volumes/custom/<v>/state?target=<m>` sent to another member answers 404 "Storage volume not found", both ways: `?target=` is not followed, and the member looks on itself. The same request sent to `<m>` answers. A container volume's state, and a custom volume's config, are followed. So the client reads a targeted volume state at the member's own `url`, with no failover; without it, every plan on the second member was refused on an unknown free capacity (its ingress volume). `test_lab.py` covers it with two members. | 0002, 0008 |
| extra | Incus 7.8, on local QEMU VMs (2026-12-23) | `corral-setup` on a bare VM, a join, both ingresses and stacks on two members all work. `make test-lab` passes against it. The recorded fixtures are still those of 7.5.1. | 0002, 0010 |
| extra | An `http` probe to a stack on another member (2026-12-23) | From corral's host: "No route to host", or the answer of an unrelated instance with the same address on corral's own member. From the other member's ingress, with BusyBox `wget -q -S` and `nc -z -v`: the right answer, and "refused" and "unreachable" stay distinct. | 0014 |
| extra | Volume export and import (Incus 7.8, 2026-12-23) | `POST .../backups` with `Accept: application/octet-stream` streams a volume. Consistent under a writer on btrfs, not on `dir`. **Exporting a btrfs snapshot directly answers 200 with a truncated archive**; a copy of the snapshot exports whole. An import keeps the source's `user.corral.*` keys and ignores `X-Incus-config`; rewriting `backup/index.yaml` sets them. A truncated import fails and leaves nothing. | 0020 |
| extra | Renaming a volume in use (Incus 7.8, btrfs, 2026-12-23) | Refused while its instance runs. With the instance stopped it works, and the instance's device follows the new name. | 0020 |
| extra | Backup targets, against test servers (2026-12-23) | vsftpd with `require_ssl_reuse` resets Python's `FTP_TLS`; resuming the control channel's session works on TLS 1.2 and 1.3. `boto3` streams an unknown length to versitygw, and leaves no object or open upload when the source fails. | 0020 |
| extra | Incremental backups of Incus exports with restic 0.20.0 (2026-12-23) | Through a prototype of its REST protocol on a unix socket: 2 MB sent for an unchanged 405 MB volume, 16 MB for 500 pages in 5% of a 315 MB file, 284 MB for 500 pages spread over all of it. A backup restored after the later ones were forgotten and pruned. The largest file was 20 MB. restic killed before the end of its input left no snapshot. | 0020 |
| extra | Backups by hand on two members (Incus 7.8, corral from its `.deb`, 2026-12-23) | To an FTP target on the other member: 150 MB volumes stored in 9 s and 12 s, the one on `node02` exported through `node01`. Read back in 4 s. After 3 MB were appended, the next backup sent 4 MB. `systemctl kill -s KILL corral-worker-long` while a 700 MB volume was being sent: restic died with it, the restarted worker resumed the step, and the backup was stored 58 s later with no extra snapshot. It left one `.part` file on the target. restic alone, with the recovery key, restored a volume whose file hashed the same as in the instance, and the description's secrets opened with that key. No copy or snapshot stayed in Incus, a new plan had no actions, and the journal had none of the FTP password, the recovery key or the stack's secret. | 0020 |
| extra | The FTP adapters against vsftpd (2026-12-23) | Put, ranges on one connection, listing without MLSD and delete work over FTPS with `require_ssl_reuse` and over FTP. An unreadable directory answers 226 to `LIST`, so the text of the reply has to be read. | 0020 |
| extra | Volume import for a restore (Incus 7.8, both members, 2026-12-23) | `volume-import-rewrite.py`. `POST /1.0/storage-pools/<pool>/volumes/custom?target=<member>` with `Content-Type: application/octet-stream` and the tar as the body, chunked or with a length. `X-Incus-name` replaces the name; `X-Incus-type: iso` makes an ISO volume of the tar, so it is left out. The target member writes the whole body to `/var/lib/incus/backups/incus_backup_*` before it answers 202, and keeps that file open until the unpack ends. A member asked for another one passes the body on and stores nothing. At the member's own address 150 MB took 0.2 to 0.5 s to send and 0.3 to 0.6 s to unpack, and 850 MB took 1.2 to 1.9 s and 1.6 to 4.0 s. Through the other member the sending took 1.3 to 1.5 s and 7.5 to 7.9 s. The operation is `Restoring custom volume backup`, cannot be cancelled (`DELETE` on it answers 400), and names the volume as its resource. While it runs, `GET /1.0/operations?recursion=1&project=<project>` lists it under `running` with the target member in `location`, and no longer once it has ended: corral's client found a 700 MiB import that way on each member, during the 1.5 s and 2.4 s Incus took to extract it. `GET /1.0?target=<member>` gives that member's own server keys, where `storage.backups_volume` is set. Incus takes the name from the index's top-level `name` and the whole config from `config.volume.config`. It ignores `config.volume.name`, `pool`, `backend`, `project` and `X-Incus-config`, and answers 400 to a `created_at` in the form PyYAML writes. The volume is listed with the index's keys from the start of the unpack, and `incusd` killed during it left the volume with part of one file and no operation. **A body that ends cleanly at a file boundary, or anywhere inside the next entry's 512-byte header, is a success with the later files missing**, and one that ends after the volume's directory entry is a success with none. A client cut before the end of its request leaves nothing, and the same holds for httpx 0.28.1 when its body iterator raises. A spool with no room answers 500 during the upload and leaves nothing. A changed byte inside a file is not noticed. **The backup's copies carry no `volatile.idmap.last` and their files are shifted (uid 1000000): at the first attach Incus shifted them again, to 2000000, and the container saw them owned by 1000000.** With the source volume's `volatile.idmap.last` in the index, root owns them. `size` comes from the index: 2GiB there gave a 2 GiB quota. 500MiB with 850 MB of files failed with `Disk quota exceeded` and left nothing on btrfs, and succeeded on `dir`, which has no quota. A PATCH of `size` below the use answers 500 and keeps the config, but the btrfs limit stays at the refused value and every later change of size is refused until the limit is set again by hand on the pool's path. A rename while the instance runs answers 500 `Volume is still in use by running instances`, on btrfs and on `dir`. With the instance stopped it takes 0.1 to 0.2 s and the device follows, so once the current volume is renamed aside the device names the old volume and has to be set. Stop, two renames, the device and start took 2.3 s on btrfs and 1.8 s on `dir`. A device's `source` can be changed instead, with the instance stopped (1.5 s with stop and start) or running (0.3 s). **On a running instance, a change that Incus refused (404, no such volume) took the mount away and left the config as it was.** The same refusal on a stopped instance changed nothing. Two members can hold volumes of the same name, and a request without `?target=` is then refused. | 0020 |
| extra | Restore on two members (Incus 7.8, corral from its `.deb`, 2026-12-23) | From an FTP target on `node02`. A 146 MiB volume on `node01`: the import took 3.0 s with the stack running, the swap 1.7 s from the stop to the ready probe, and the stack was active 7.2 s after the apply. An 811 MiB volume on `node02`, sent by corral on `node01`: 24.2 s, 3.0 s and 29.8 s. Each restore brought back a file changed after the backup and removed one written after it, with root as the owner inside the container. The backup of the stack on `node01` into a new stack on `node02` took 8.3 s. Its generated secret was set from the backup, and the instance made afterwards had the same value as the source's. `systemctl kill -s KILL corral-worker-long` during the upload of the 811 MiB import left no volume and no Incus operation. The restarted worker took the operation up 35 s later and the restore completed 68 s after the kill. Killed again while Incus extracted, the worker came back after Incus had forgotten the operation it had recorded, so it deleted the volume and imported it again: 69 s. A kept volume is listed with its size and its use, and its delete plan ran in 1.1 s. A stale plan answered 409 and a map that names a volume the stack does not declare answered 422. **A `DELETE` of a volume that Incus is importing is held until the volume is extracted and then deletes it, and the import ends in success**: 32 of 32 with a 700 MiB archive, held 0.4 to 2.0 s. In 2 of them the import was still listed as running when the delete was answered. The first block of a real export is a plain ustar header named `backup/index.yaml`, with no pax record before it. A volume list with `?target=` holds that member's volumes only. corral wrote none of the FTP password, the recovery key or the stacks' secrets to the journal of either member. Afterwards no volume carried a restore's or a backup's key, and a new plan of each stack had no actions. Every byte of `node02`'s pool was booked, so it was grown from 20 to 30 GiB to hold a second copy of a volume. | 0020 |

Not measured yet: 0.2, 0.3, 0.5 and 0.8 (quorum, upgrades, metrics across members, moves). They
need two or three members, and the first install has one.

## Not measured yet (2026-10-13)

Built from the Incus 7.5.1 documentation and REST spec, without a lab (its VMs were gone). Each
needs `make test-lab` coverage once a lab exists again:

- rename, cold move to another member (`POST /1.0/instances/<n>?target=` with `migration`),
  copy (`source.type: copy`) and rebuild: their bodies, and whether a copy keeps the source's
  config and devices when the request gives none;
- backups: create, export as a stream, delete, and the expiry Incus applies;
- the graphical console: `console` of type `vga`, one operation for every SPICE channel, and
  spice-html5 against it;
- the event stream: `/1.0/events?type=lifecycle&all-projects=true` through the client, and
  whether one member's stream carries every member's events.

Measured on gb (read-only): the shapes of `/1.0/warnings`, `/1.0/metadata/configuration`,
`/1.0/images`, `/1.0/certificates`, an instance's `logs`, and the files API's headers.

## Files

- `check-stacks.sh`: after setup, on the VM: `stacks/lab-shop.yaml` through the CLI as the admin:
  a refused plan, a provided secret, an apply, what it left in Incus, an empty second plan, and
  a delete (PLAN 2).
- `check-monitor.sh`: after setup, on the VM: the live monitor's websocket read for a few
  samples while a container burns one CPU (ADR 0016).
- `check-instances.sh`: after setup, on the VM: a hand-made container stopped, started,
  reconfigured, snapshotted and restored through the API, its terminal driven through corral's
  websocket, and its deletion (ADR 0015).
- `check-ingress.sh`: after setup, on the VM: the ingress enabled, `examples/stacks/hello.yaml`
  applied with its route and asked over HTTPS and HTTP, then both deleted (PLAN 4).
- `stacks/lab-shop.yaml`: an OCI database with a volume and a generated secret, an OCI web server
  with a file and a provided secret, and a plain Incus image. Every probe kind runs once.

- `preseed-standalone.yaml`: the standalone server that 0.9 starts from.
- `preseed-bootstrap.yaml`: the cluster-of-one bootstrap that `corral setup` renders (0.1).
- `oci-launch.sh`: an OCI launch through the REST API, with the secret in the body (0.4).
- `op-reconnect.sh`: disconnect, reconnect, and how long a finished operation is kept (0.7).
- `loop-pool-grow.sh`: a loop-backed pool, created with a size and grown online.
- `volume-import-rewrite.py`: a volume's export imported under another name and with other keys.
- `restore-controls.py`: the negative controls of restore. Each breaks one guard in the source,
  runs the tests that have to fail without it and puts the source back (ADR 0020, step 3).
- `dnsmasq-reload.sh`: how dnsmasq picks up records written as files (run in a throwaway container).
- `incus-api-probe.py`: what the Incus client's design depends on (ETag, wait, errors, scope).
- `record-cluster-fixtures.py`: pools, member-specific config, resources, every project's
  volumes and instances, volume state, and a pool grow and shrink (PLAN 1.4).
- `record-incus-fixtures.py`: records real responses as the client's test fixtures
  (`backend/tests/infrastructure/incus/fixtures/`). Re-run it after an Incus upgrade and diff them.
- `check-sign-in.sh`: after setup, on the VM: the panel form, kinit plus the CLI, and pam_krb5.
- `check-cluster-api.sh`: after setup, through the API: the inventory, the pools, a grow, a refused
  shrink, and a grow refused without CSRF.
- `make-gb-like.sh`: builds `corral-lab-3` to look like the LAN server before corral, for
  testing setup on a host that is already in use.
- `rebuild.sh`: deletes and rebuilds both lab VMs bare: Ubuntu 26.04, no Incus, and an empty disk.

What the lab held, in order:

- On 2026-10-12, after the phase 0 measurements, the VMs were rebuilt clean. Then:
  - `corral-lab-1` was set up by `corral-setup` from the `.deb`: domain `lab.corral.test`, a
    15 GiB loop pool `corral`, a KDC and admin `ana`. Its `/etc/hosts` stood in for the LAN DNS.
  - `corral-lab-2` ran Incus 7.5.1, bootstrapped from `preseed-bootstrap.yaml`, with a `dir` pool
    `dirpool` holding an unmanaged instance `gb-like`, a loop pool `looppool` with an unquoted
    volume `nosize`, and a project `team-b` with a custom volume `b-data`.
    `record-cluster-fixtures.py` expects all of these, and the default `make test-lab` too.
  - `corral-lab-3` came from `make-gb-like.sh`.

  The project was deleted the same day, before corral was installed on the LAN server.
- On 2026-10-13, for phase 2, only `corral-lab-1` was rebuilt, and set up the same way from the
  phase 2 `.deb`, worker included. Its API is published on the LAN server at
  `192.0.2.10:18443` (a `nat=true` proxy device, `eth0` pinned to 10.42.0.51), and it trusts
  the lab client certificate. Against it: `make test-lab LAB_POOL=corral LAB_LOOP_POOL=corral
  LAB_OBJECTS=setup LAB_CREDS=<a directory with the client pair and its server.crt>`.
  Rebuilding `corral-lab-2`'s hand-made objects is left until a fixture needs re-recording.
