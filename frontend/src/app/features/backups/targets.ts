import { BackupTarget, SettingValue, TargetField } from '../../core/api-types';
import { t } from '../../core/i18n';

export type FormValues = Record<string, SettingValue>;

export function kindLabel(kind: string): string {
  return t().backups.kinds[kind] ?? kind;
}

/** The form's starting values. A stored secret is never sent back, so it starts empty. */
export function initialValues(fields: readonly TargetField[], stored: FormValues = {}): FormValues {
  return Object.fromEntries(fields.map((f) => [
    f.name,
    f.secret ? '' : (stored[f.name] ?? f.default ?? (f.type === 'boolean' ? false : '')),
  ]));
}

/** The `settings` of a POST or PUT. An empty field is left out: on a PUT, a secret keeps its value. */
export function settingsBody(fields: readonly TargetField[], values: FormValues): FormValues {
  const body: FormValues = {};
  for (const field of fields) {
    const value = values[field.name];
    if (field.type === 'boolean') {
      body[field.name] = value === true;
      continue;
    }
    const raw = String(value ?? '');
    const text = field.secret ? raw : raw.trim();
    if (text !== '') {
      body[field.name] = field.type === 'number' ? Number(text) : field.type === 'pem' ? raw : text;
    }
  }
  return body;
}

export function mustFill(field: TargetField, target: BackupTarget | null): boolean {
  return field.required && !(field.secret && target?.secrets_set.includes(field.name));
}

/** Where a target points: `user@host:port/prefix` or `endpoint/bucket/prefix`. */
export function location({ settings, prefix }: Pick<BackupTarget, 'settings' | 'prefix'>): string {
  const { host, port, user, endpoint, bucket } = settings;
  const base = host
    ? `${user ? `${user}@` : ''}${host}${port ? `:${port}` : ''}`
    : [endpoint, bucket].filter(Boolean).map((part) => trimSlashes(String(part))).join('/');
  return [base, trimSlashes(prefix)].filter(Boolean).join('/');
}

export function trimSlashes(text: string): string {
  return text.replace(/^\/+|\/+$/g, '');
}
