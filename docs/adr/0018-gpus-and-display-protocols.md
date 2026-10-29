# ADR 0018

A service can declare a GPU, and corral checks before it plans that the member has the card and
that nobody holds it in a way that excludes the new instance. A route can name the display
protocol it serves, and the panel offers it next to SPICE when an admin opens an instance's
screen.

## Context

The operator wants several instances to use one GPU: one decodes video, another runs a desktop
seen from a browser (decided 2026-10-13). Until now a GPU was a raw device under `incus.devices`,
typed by PCI address with nothing checked, and a VM's screen was SPICE only.

Incus 7.5.1, which the lab and the LAN server run, has five GPU types:

- `physical` passes the whole card. A container shares it with the host and with any other
  container (the device nodes are bind-mounted). A VM takes it away from the host through vfio,
  so it is that VM's alone.
- `native-context` (VMs, since Incus 7.3) is virtio-gpu with virglrenderer: the host's driver
  draws for any number of VMs. OpenGL and Vulkan; Linux guests only.
- `sriov` (VMs) passes one virtual function. The card has a fixed number of them enabled.
- `mdev` (VMs) creates a mediated device from one of the card's profiles (NVIDIA vGPU, Intel
  GVT-g).
- `mig` (containers) passes an NVIDIA MIG instance, made beforehand.

SPICE needs nothing in the guest and works from the firmware on, but a remote client gets the
screen as images or as an MJPEG or VP8 stream, and spice-html5 decodes nothing else. A desktop
that draws with the GPU is seen well only through a server inside the guest that encodes the
screen with the GPU (H.264, HEVC, AV1) for a browser that decodes it: KasmVNC, Selkies or
Sunshine with moonlight-web. Each of these ships its own web client.

## Decision

- **`gpu` is a service field** (`docs/manifest.md`): `type` (Incus's `gputype`), `pci` (always
  required), `mdev` (the profile, for `mdev`) and `mig` (the MIG instance's UUID, for `mig`). It
  renders to the device `gpu`, which `incus.devices` may no longer name. A VM may use
  `physical`, `native-context`, `sriov` and `mdev`; a container `physical` and `mig`. Its change
  class is `restart`: Incus hotplugs no GPU into a VM.
- **`pci` is required** because otherwise Incus picks the card, and corral could not say which
  one is held. The panel fills it from the member's hardware; nobody types it there.
- **Plan reads the member's `/1.0/resources` and every instance on the member**, and refuses
  - a `pci` the member has no GPU at;
  - `sriov` on a card with no virtual function enabled, or with every one already given out;
  - `mdev` with a profile the card does not offer, or has none left of;
  - `native-context` on a card with no render node;
  - a VM's `physical` on a card that any other instance uses, and any use of a card that a VM
    holds with `physical`.

  A GPU device without `pci` on another instance (a container's that matches every card, a VM's
  matched by vendor) may be on any card, so it counts as on each one: unknown is not zero. Every
  instance counts, running or not, as booked capacity does. What was read of the holders is in
  the plan's hash, so an apply after someone else took the card is refused.
- **A standalone instance takes the same `gpu` field** and the same check (ADR 0017).
- **The hardware page shows each GPU** with its PCI address, driver, render node, virtual
  functions, mdev profiles and the instances that hold it.
- **A route may name a display protocol** with `display`: `kasmvnc`, `selkies`,
  `moonlight-web`, `novnc` or `guacamole`. It changes nothing in the route; the panel lists it
  in the instance's screen menu, next to SPICE for a VM, and opens the route's URL in a new tab.
- **The display's web client is the guest's, on the route's own origin**, never on the panel's.
  A client that the guest serves on the panel's origin would be the guest's script with the
  admin's session. The route's origin has no corral cookie, so the client signs in with its own
  password, which the manifest can generate as a secret and pass in `env` or `files`.
- **The display server runs inside the guest**, installed by the manifest (image, `files`,
  cloud-init). corral installs nothing in a guest.

## Consequences

- The user's case runs as two services on one member: the decoder in a container with
  `physical` (shared), and the desktop in a VM with `native-context` (Linux) or `sriov`, or in a
  container with `physical` and a display server, which needs no VM.
- A display reaches the browser through the ingress: HTTP and WebSocket only. KasmVNC (WebCodecs
  over its WebSocket) works through it. WebRTC media (Selkies, moonlight-web) needs UDP from the
  browser to the guest, or a TURN server; until a TURN stack exists, they fall back to their
  WebSocket transport where they have one.
- Unmanaged instances keep SPICE only: a display is a route, and a route belongs to a stack.
- Setup does not yet detect the IOMMU or the vfio modules a VM's `physical`, `sriov` and `mdev`
  need. Incus refuses the start with its own message.
- Measuring `native-context` and a display server on the lab is PLAN's "GPUs and displays" item.

## As built: a desktop in the browser (2026-10-13)

Measured on the LAN server with a container and KasmVNC 1.5.0 set up by hand, then made a form
option (docs/manifest.md, "A desktop in the browser"):

- **`gpu` takes `gid` and `mode`, for a container only.** Incus makes `/dev/dri/*` `root:root 0660`
  in a container, so a desktop user got `Permission denied` on `card0`, and a `chmod` inside the
  guest is undone at the next start. A VM's `gpu` refuses both: its guest manages its nodes.
- **The new-instance form writes the whole setup into the manifest**: a provided secret for the
  password, the script and the password file in `files`, cloud-init's `runcmd` to run it on a
  cloud image, the `display: kasmvnc` route, and an exec ready probe on the systemd unit. corral
  still installs nothing in a guest. A container only: `files` are written before the first
  start, and a stopped VM has no agent to write them.
- **XFCE, not GNOME.** GNOME on Ubuntu 26.04 has no Xorg session, and KasmVNC is an X server.
- **KasmVNC serves plain HTTP**, since the ingress proxies to HTTP; its default HTTPS gave a 502.
- The bookworm `.deb` runs on Ubuntu 26.04; KasmVNC publishes none for it yet.
- Measured on node01 (2026-10-13) with an unmanaged container given what the form's manifest
  renders (`images:ubuntu/26.04/cloud` as a container, the GPU with `gid: 44, mode: "0660"`, the
  two files pushed before the first start, the cloud-init): the cloud image boots as a container;
  the first boot reaches a running XFCE in 177 s; `desk` can open `renderD128` and Xvnc runs with
  `-hw3d`; port 8444 answers 401 without the password and 200 with it; all of it is back after a
  restart. A first try failed on an Ubuntu mirror mid-sync (`Hash Sum mismatch`), and cloud-init
  runs the script once, so the script retries its package installs.
- Not measured yet: the same through corral's plan and apply, which waits for the new build on
  the LAN server.

## As built: GPU sensors (2026-10-29)

The operator asked to see each GPU's use. Incus 7.5.1 reports none: `/1.0/metrics` has no GPU
line, and `/1.0/resources` describes the card only. The member's sysfs has some of it, and a
container sees the host's `/sys/bus/pci` (measured on gb with `incus file pull`: `dns`, `db` and
`ingress-node01-caddy` all read the A770's `temp1_input`). A file read emits no lifecycle event.

- **The sensors are read through the member's ingress instance**, with Incus's file API, every
  two seconds (`domains/monitor/gpus.py`, the sampler). corral owns that instance and it runs on
  every member with an ingress, so no guest of the operator's is touched and nothing is
  installed on the host (ADR 0002). Which files a card has is looked up once a minute.
- **A sysfs file ends short.** Incus declares its stat size, 4096, as `Content-Length`, sends the
  real bytes (`55000\n`) and closes the connection (measured on gb with curl and httpx). The
  client's `read_pseudo_file` keeps what arrived; `read_file` rightly calls that a lost answer.
  Each such read costs a new connection. A sysfs directory is listed only with a trailing slash:
  without it, Incus answers the symlink `/sys/bus/pci/devices/<pci>` with its target.
- **What is read**: hwmon's temperature, fan, power limit, and power (`power1_average` or
  `power1_input`, or the rate of the `energy1_input` counter, which i915 has); i915's and xe's
  current and maximum frequency; amdgpu's `gpu_busy_percent` and VRAM used and total.
- **Unknown is not zero.** A member without a running ingress has every figure unknown, with the
  reason. A figure the driver does not publish is null: Intel's use and VRAM need perf or
  debugfs, which a container cannot read, and NVIDIA's driver publishes nothing in sysfs (NVML
  on the host would). A card a VM holds through vfio has no sensor at all.
- **The figures are the ingress's view of sysfs.** The ingress runs only Caddy, and the figures
  only show; nothing is decided on them.
- **Shown on the member's hardware page**, under "GPU en vivo", beside the holders.
- Measured on node01's A770 (i915, kernel 7.0): 58 °C, 190 W limit, 2400 MHz maximum, 0 MHz
  while idle (RC6). Not yet measured: an amdgpu or xe card.
- Not done: use per instance. Each DRM client's `/proc/<pid>/fdinfo` has its engine time and
  its VRAM (`drm-engine-*`, `drm-resident-local0`, seen in `llm` on gb), but reading it means
  walking every process of every holder.
