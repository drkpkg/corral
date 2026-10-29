import { t } from '../../core/i18n';
import { IncusFields } from './advanced';

/**
 * A desktop in the browser (docs/manifest.md): XFCE and KasmVNC in a container, set up by the
 * manifest at first boot, since corral installs nothing in a guest (ADR 0018). The form writes
 * the script, its password file, the cloud-init that runs it, the route and the ready probe.
 */
export const DESKTOP_SECRET = 'desktop-password';
export const DESKTOP_PORT = 8444;
export const DESKTOP_SCRIPT_PATH = '/usr/local/sbin/corral-desktop';
export const DESKTOP_PASSWORD_PATH = '/etc/corral-desktop-password';
/** The Debian family's fixed `video` group: both device nodes get it, and `desk` is in it. */
export const VIDEO_GID = 44;

/** KasmVNC 1.5.0's .deb per Debian codename, with its sha256. bookworm's runs on Ubuntu 26.04. */
export const DESKTOP_SCRIPT = String.raw`#!/bin/sh
# A desktop in the browser (corral, docs/manifest.md): XFCE and KasmVNC for the user desk,
# on port 8444 over plain HTTP behind the ingress, started at every boot. Run once by cloud-init;
# running it again converges.
set -eu
export DEBIAN_FRONTEND=noninteractive
user=desk
version=1.5.0
[ "$(dpkg --print-architecture)" = amd64 ] || { echo "corral-desktop: amd64 only" >&2; exit 1; }
. /etc/os-release
case "$VERSION_CODENAME" in
  noble)  build=noble;    sum=f599fe02e2175b9817b6165f74a5d2bebdc73118dde9181ba3410963bed7ae1e ;;
  trixie) build=trixie;   sum=80b241de7dfe53bba2b7e1cc5ac8c5246d72271efa16be2d4f76607f30fab1c4 ;;
  *)      build=bookworm; sum=770fd3df51510beecc89666879d82faf411276e68c6e11df612f736b891b5f71 ;;
esac
# cloud-init runs this once, so a mirror caught mid-sync (Hash Sum mismatch) gets a few more tries.
packages() {
  for attempt in 1 2 3 4 5; do
    apt-get update && apt-get install -y "$@" && return 0
    sleep 30
  done
  return 1
}
if ! dpkg -s kasmvncserver >/dev/null 2>&1; then
  packages ca-certificates curl xfce4 xfce4-terminal dbus-x11
  deb=$(printf '/var/cache/kasmvncserver_%s_%s_amd64.deb' "$build" "$version")
  curl -fsSL -o "$deb" "https://github.com/kasmtech/KasmVNC/releases/download/v$version/$(basename "$deb")"
  echo "$sum  $deb" | sha256sum -c -
  packages "$deb"
  rm -f "$deb"
fi
id "$user" >/dev/null 2>&1 || useradd -m -s /bin/bash "$user"
for group in video render ssl-cert; do
  if getent group "$group" >/dev/null; then usermod -aG "$group" "$user"; fi
done
home=$(getent passwd "$user" | cut -d: -f6)
uid=$(id -u "$user")
node=$(ls /dev/dri/renderD* 2>/dev/null | head -n 1 || true)
install -d -o "$user" -g "$user" "$home/.vnc"
cat > "$home/.vnc/kasmvnc.yaml" <<EOF
desktop:
  gpu:
    hw3d: $([ -n "$node" ] && echo true || echo false)
    drinode: $([ -n "$node" ] && echo "$node" || echo /dev/dri/renderD128)
network:
  protocol: http
  interface: 0.0.0.0
  websocket_port: 8444
  ssl:
    require_ssl: false
EOF
# Snap apps run with their own HOME, so the session names its X authority for them.
cat > "$home/.vnc/xstartup" <<'EOF'
#!/bin/sh
unset SESSION_MANAGER DBUS_SESSION_BUS_ADDRESS
export XAUTHORITY="$HOME/.Xauthority"
dbus-update-activation-environment --systemd DISPLAY XAUTHORITY
exec dbus-launch --exit-with-session startxfce4
EOF
chmod 755 "$home/.vnc/xstartup"
touch "$home/.vnc/.de-was-selected"
chown -R "$user:$user" "$home/.vnc"
password=$(cat /etc/corral-desktop-password)
printf '%s\n%s\n' "$password" "$password" | su - "$user" -c "vncpasswd -u $user -w"
loginctl enable-linger "$user" || true
cat > /etc/systemd/system/corral-desktop.service <<EOF
[Unit]
Description=KasmVNC desktop of $user (corral)
After=network-online.target user@$uid.service
Wants=user@$uid.service

[Service]
Type=forking
User=$user
Environment=XDG_RUNTIME_DIR=/run/user/$uid
ExecStart=/usr/bin/vncserver :1
ExecStop=/usr/bin/vncserver -kill :1
Restart=on-failure

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable corral-desktop
systemctl restart corral-desktop
`;

const USER_DATA = `#cloud-config
runcmd:
  - [${DESKTOP_SCRIPT_PATH}]
`;

/** The cloud variant of a Debian or Ubuntu image, which runs cloud-init; null for any other. */
export function desktopImage(image: string): string | null {
  const match = /^images:(debian|ubuntu)\/([a-z0-9.]+)(\/cloud)?$/.exec(image.trim());
  return match ? `images:${match[1]}/${match[2]}/cloud` : null;
}

/** The advanced options with the desktop's cloud-init, or why they cannot take it. */
export function desktopIncus(incus: IncusFields | null): IncusFields | string {
  if (incus?.config?.['cloud-init.user-data']) {
    return t().instance.desktop.userDataTaken;
  }
  return { ...incus, config: { ...incus?.config, 'cloud-init.user-data': USER_DATA } };
}
