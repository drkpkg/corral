import { BackupTarget, TargetField } from '../../core/api-types';
import { initialValues, location, mustFill, settingsBody } from './targets';

function field(name: string, type: TargetField['type'] = 'text', extra: Partial<TargetField> = {}): TargetField {
  return { name, type, required: false, secret: false, default: null, ...extra };
}

const FIELDS = [
  field('host', 'text', { required: true }), field('port', 'number', { default: 21 }),
  field('password', 'text', { required: true, secret: true }), field('allow_http', 'boolean'), field('ca', 'pem'),
];

const STORED = { secrets_set: ['password'] } as BackupTarget;

describe('a backup target form', () => {
  it('leaves an untouched secret and empty fields out of an edit', () => {
    const values = initialValues(FIELDS, { host: 'nas', port: 2121, ca: null });
    expect(settingsBody(FIELDS, values)).toEqual({ host: 'nas', port: 2121, allow_http: false });
  });

  it('sends a typed secret and a PEM as written, and trims the rest', () => {
    const values = { ...initialValues(FIELDS), host: ' nas ', password: ' p w ', ca: 'PEM\n' };
    expect(settingsBody(FIELDS, values)).toEqual({ host: 'nas', port: 21, password: ' p w ', allow_http: false, ca: 'PEM\n' });
  });

  it('requires a secret only while none is stored', () => {
    expect(mustFill(FIELDS[2], null)).toBe(true);
    expect(mustFill(FIELDS[2], STORED)).toBe(false);
    expect(mustFill(FIELDS[0], STORED)).toBe(true);
  });

  it('says where a target points', () => {
    expect(location({ settings: { user: 'bk', host: 'nas', port: 21 }, prefix: '/corral/' })).toBe('bk@nas:21/corral');
    expect(location({ settings: { endpoint: 'https://s3.lan/', bucket: 'bk' }, prefix: '' })).toBe('https://s3.lan/bk');
  });
});
