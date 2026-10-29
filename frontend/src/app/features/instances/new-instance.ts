import { HardwareGpu } from '../../core/api-types';
import { Gpu } from '../../core/generated/stack.v1';
import { IncusFields } from './advanced';
import { DESKTOP_PASSWORD_PATH, DESKTOP_PORT, DESKTOP_SCRIPT, DESKTOP_SCRIPT_PATH, DESKTOP_SECRET, VIDEO_GID } from './desktop';

/** The one-service manifest the new-instance form writes when the instance is to be a stack. */
export interface InstanceDraft {
  name: string;
  project: string;
  member: string;
  type: 'container' | 'vm';
  image: string;          // "images:debian/13" or "docker.io/library/nginx:1.27"
  cpu: number;
  memory: string;
  disk: string;
  /** A GPU of the member (ADR 0018). */
  gpu?: Gpu | null;
  /** A desktop in the browser (desktop.ts): the image is already its cloud variant, and the
   * cloud-init that runs the script is already in `incus`. */
  desktop?: boolean;
}

/** What the form holds of the GPU; `pci` empty is none. */
export interface GpuChoice {
  pci: string;
  type: Gpu['type'];
  mdev: string;
  mig: string;
}

/** The types this card can be given to a new instance of `kind` as (ADR 0018). */
export function gpuTypes(kind: 'container' | 'vm', card: HardwareGpu | null): Gpu['type'][] {
  if (!card) return [];
  if (kind === 'container') return ['physical', 'mig'];
  const types: Gpu['type'][] = ['physical'];
  if (card.render) types.push('native-context');
  if (card.sriov?.enabled) types.push('sriov');
  if (Object.keys(card.mdev).length) types.push('mdev');
  return types;
}

/** The manifest's `gpu` field, or null for none. A type the instance's kind cannot take is none. */
export function gpuOf(kind: 'container' | 'vm', choice: GpuChoice): Gpu | null {
  const allowed: Gpu['type'][] = kind === 'vm' ? ['physical', 'native-context', 'sriov', 'mdev'] : ['physical', 'mig'];
  if (!choice.pci || !allowed.includes(choice.type)) return null;
  return {
    type: choice.type, pci: choice.pci,
    ...(choice.type === 'mdev' ? { mdev: choice.mdev } : {}),
    ...(choice.type === 'mig' ? { mig: choice.mig } : {}),
  };
}

export function imageOf(reference: string): { incus: string } | { oci: string } {
  return reference.startsWith('images:') ? { incus: reference } : { oci: reference };
}

/** The service is `app`, so the instance is `<name>-app` (names are derived, ADR 0009). */
export function oneServiceManifest(d: InstanceDraft, incus: IncusFields | null = null): string {
  const image = reference(d.image);
  return `apiVersion: corral/v1
kind: Stack
metadata:
  name: ${d.name}
  project: ${d.project}
spec:
  placement: {member: ${d.member}}
${d.desktop ? `  secrets:\n    ${DESKTOP_SECRET}: {provided: true}\n` : ''}  services:
    app:
      type: ${d.type}
      image: {${image}}
      resources: {cpu: ${d.cpu}, memory: ${d.memory}, disk: ${d.disk}}
${d.gpu ? gpuYaml(d.desktop && d.type === 'container' ? { ...d.gpu, gid: VIDEO_GID, mode: '0660' } : d.gpu) : ''}${d.desktop ? desktopYaml(d.name) : ''}${incus ? incusYaml(incus) : ''}`;
}

/** The script and its password, the route the panel opens, and a probe that waits for the
 * first boot's install (desktop.ts). */
function desktopYaml(name: string): string {
  const script = DESKTOP_SCRIPT.replaceAll('${', '$${').trimEnd().split('\n').map((line) => (line ? `            ${line}` : '')).join('\n');
  return `      files:
        - path: ${DESKTOP_SCRIPT_PATH}
          mode: "0755"
          content: |
${script}
        - {path: ${DESKTOP_PASSWORD_PATH}, mode: "0600", content: "\${secret:${DESKTOP_SECRET}}"}
      routes:
        - {host: "${name}.\${cluster.domain}", port: ${DESKTOP_PORT}, websocket: true, display: kasmvnc}
      probes:
        ready: {exec: [systemctl, is-active, --quiet, corral-desktop], timeout: 20m}
`;
}

function gpuYaml(gpu: Gpu): string {
  const fields = [`type: ${gpu.type}`, `pci: ${JSON.stringify(gpu.pci)}`];
  if (gpu.mdev) fields.push(`mdev: ${JSON.stringify(gpu.mdev)}`);
  if (gpu.mig) fields.push(`mig: ${JSON.stringify(gpu.mig)}`);
  if (gpu.gid !== undefined) fields.push(`gid: ${gpu.gid}`);
  if (gpu.mode) fields.push(`mode: ${JSON.stringify(gpu.mode)}`);
  return `      gpu: {${fields.join(', ')}}\n`;
}

/** Block style, so a cloud-init script reads as itself in the editor. */
function incusYaml(incus: IncusFields): string {
  const lines = ['      incus:'];
  if (incus.config) {
    lines.push('        config:');
    for (const [key, value] of Object.entries(incus.config)) {
      lines.push(`          ${JSON.stringify(key)}: ${scalar(value, '            ')}`);
    }
  }
  if (incus.devices) {
    lines.push('        devices:');
    for (const [name, options] of Object.entries(incus.devices)) {
      lines.push(`          ${JSON.stringify(name)}:`);
      for (const [key, value] of Object.entries(options)) {
        lines.push(`            ${JSON.stringify(key)}: ${scalar(value, '              ')}`);
      }
    }
  }
  return lines.join('\n') + '\n';
}

/** A manifest interpolates `${`; a value typed here means it literally (`$${`, docs/manifest.md). */
function scalar(value: string, indent: string): string {
  const text = value.replaceAll('${', () => '$${');
  // A block keeps one trailing newline (`|`) or none (`|-`); anything else stays a JSON string.
  if (!text.includes('\n') || /^\s/.test(text) || text.endsWith('\n\n') || text.includes('\r')) {
    return JSON.stringify(text);
  }
  const body = text.endsWith('\n') ? text.slice(0, -1) : text;
  const block = body.split('\n').map((line) => (line ? indent + line : '')).join('\n');
  return `${text.endsWith('\n') ? '|' : '|-'}\n${block}`;
}

function reference(text: string): string {
  return text.startsWith('images:') ? `incus: ${JSON.stringify(text)}` : `oci: ${JSON.stringify(text)}`;
}
