import schema from '../../../../../schema/stack.v1.json';
import { ConfigKey } from '../../core/api-types';
import { Service } from '../../core/generated/stack.v1';
import { t } from '../../core/i18n';

export type InstanceType = 'container' | 'vm';
export type IncusFields = NonNullable<Service['incus']>;

/** A device as the forms edit it: its options as `key=value` lines, `type` apart. */
export interface DeviceRow {
  name: string;
  type: string;
  options: string;
  original: string | null;  // the row as it was read, `type` included; null for a new one
}

/** What the new-instance form asks beyond type, image and resources. */
export interface AdvancedDraft {
  nesting: boolean;
  secureboot: boolean;
  autostart: boolean;
  userData: string;
  config: { key: string; value: string }[];
  devices: DeviceRow[];
}

export const emptyAdvanced = (): AdvancedDraft => ({
  nesting: false, secureboot: true, autostart: false, userData: '', config: [], devices: [],
});

export const DEVICE_TYPES: { type: string; hint?: string }[] = [
  { type: 'disk' },
  { type: 'proxy', hint: 'listen=tcp:0.0.0.0:8080\nconnect=tcp:127.0.0.1:80' },
  { type: 'nic', hint: 'nictype=macvlan\nparent=eno1' },
  { type: 'gpu', hint: 'gputype=physical\nid=0' },
  { type: 'usb', hint: 'vendorid=0bda\nproductid=8153' },
  { type: 'unix-char', hint: 'source=/dev/ttyUSB0' },
  { type: 'unix-block', hint: 'source=/dev/sdb' },
  { type: 'pci', hint: 'address=0000:01:00.0' },
  { type: 'tpm', hint: 'path=/dev/tpm0' },
  { type: 'infiniband', hint: 'nictype=physical\nparent=ib0' },
];

/** Whether Incus documents the key for this type: its metadata says so in `condition`. */
export function appliesTo(key: ConfigKey, type: InstanceType): boolean {
  const condition = key.condition ?? '';
  if (type === 'vm') {
    return !/container/.test(condition) || /virtual machine/.test(condition);
  }
  return condition !== 'virtual machine';
}

// The names a manifest's `incus` refuses, read from the schema (the single source, ADR 0004).
interface RefusedNames { propertyNames: { not: { anyOf: { pattern?: string; enum?: string[] }[] } } }
const incusSchema = schema.$defs.service.properties.incus.properties;
const refusals = (part: RefusedNames) =>
  part.propertyNames.not.anyOf.map((r) => (name: string) =>
    r.pattern ? new RegExp(r.pattern).test(name) : !!r.enum?.includes(name));
const configRefusals = refusals(incusSchema.config as unknown as RefusedNames);
const deviceRefusals = refusals(incusSchema.devices as unknown as RefusedNames);

export const refusedKey = (key: string) => configRefusals.some((refused) => refused(key));
export const refusedDevice = (name: string) => deviceRefusals.some((refused) => refused(name));

/** Keys and devices that reach past the instance into the host: shown behind a warning. */
export function keyReachesHost(key: string): boolean {
  return /^(raw\.|security\.idmap|security\.syscalls\.|linux\.kernel_modules)/.test(key);
}

export function deviceReachesHost(type: string, options: Record<string, string>): boolean {
  return ['gpu', 'usb', 'unix-char', 'unix-block', 'unix-hotplug', 'pci', 'infiniband'].includes(type)
    || (type === 'disk' && (options['source'] ?? '').startsWith('/'));
}

export function parseOptions(text: string): Record<string, string> | string {
  const options: Record<string, string> = {};
  for (const line of text.split('\n').map((l) => l.trim()).filter(Boolean)) {
    const at = line.indexOf('=');
    if (at < 1) {
      return t().instance.advanced.notKeyValue(line);
    }
    const key = line.slice(0, at).trim();
    if (key === 'type') {
      return t().instance.advanced.typeApart;
    }
    options[key] = line.slice(at + 1).trim();
  }
  return options;
}

export function deviceRows(devices: Record<string, Record<string, string>>, names: string[]): DeviceRow[] {
  return names.filter((name) => devices[name]).map((name) => {
    const { type = '', ...options } = devices[name];
    const text = Object.entries(options).map(([k, v]) => `${k}=${v}`).join('\n');
    return { name, type, options: text, original: `${type}\n${text}` };
  });
}

/** The devices the rows describe, or what is wrong with them. */
export function devicesOf(rows: DeviceRow[]): Record<string, Record<string, string>> | string {
  const devices: Record<string, Record<string, string>> = {};
  for (const row of rows) {
    const name = row.name.trim();
    if (!name || !row.type) {
      return t().instance.advanced.nameAndType;
    }
    if (devices[name]) {
      return t().instance.advanced.deviceTwice(name);
    }
    const options = parseOptions(row.options);
    if (typeof options === 'string') {
      return `${name}: ${options}.`;
    }
    devices[name] = { type: row.type, ...options };
  }
  return devices;
}

/** The manifest's `incus` field for the draft: null when it adds nothing, a message when wrong. */
export function incusOf(type: InstanceType, draft: AdvancedDraft): IncusFields | null | string {
  const config: Record<string, string> = {};
  if (type === 'container' && draft.nesting) {
    config['security.nesting'] = 'true';
  }
  if (type === 'vm' && !draft.secureboot) {
    config['security.secureboot'] = 'false';
  }
  if (draft.autostart) {
    config['boot.autostart'] = 'true';
  }
  if (draft.userData.trim()) {
    config['cloud-init.user-data'] = draft.userData;
  }
  for (const row of draft.config) {
    const key = row.key.trim();
    if (!key) {
      continue;
    }
    if (refusedKey(key)) {
      return t().instance.advanced.keyRefused(key);
    }
    config[key] = row.value;
  }
  const devices = devicesOf(draft.devices);
  if (typeof devices === 'string') {
    return devices;
  }
  const refused = Object.keys(devices).find(refusedDevice);
  if (refused) {
    return t().instance.advanced.deviceRefused(refused);
  }
  const incus: IncusFields = {};
  if (Object.keys(config).length) {
    incus.config = config;
  }
  if (Object.keys(devices).length) {
    incus.devices = devices;
  }
  return Object.keys(incus).length ? incus : null;
}
