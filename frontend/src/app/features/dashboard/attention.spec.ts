import { BackupAttentionKind, IncusWarning, Stack } from '../../core/api-types';
import { NodeRow } from '../../core/cluster.store';
import { attention } from './attention';

const node = (name: string, status: string): NodeRow => ({
  name, status, roles: [], groups: [], live: null, cpuShare: null, ramShare: null, diskShare: null,
  instances: 0, running: 0, message: '',
});
const stack = (name: string, status: string) => ({ id: `id-${name}`, name, status }) as Stack;
const warning = (uuid: string, severity: IncusWarning['severity'], status: IncusWarning['status'] = 'new') =>
  ({ uuid, type: `type-${uuid}`, message: '', severity, status }) as IncusWarning;

describe('what needs attention', () => {
  it('is empty while everything is healthy', () => {
    expect(attention([node('gb', 'online'), node('rocket', 'evacuated')], [stack('web', 'active')], { status: 'ok', warnings: [] })).toEqual([]);
  });

  it('lists failures first, then what corral does not know, then warnings, and what was seen last', () => {
    const items = attention(
      [node('a', 'degraded'), node('b', 'unknown'), node('c', 'offline')],
      [stack('shop', 'unknown'), stack('blog', 'failed'), stack('wiki', 'active')],
      { status: 'ok', warnings: [warning('1', 'low'), warning('2', 'high', 'acknowledged'), warning('3', 'high'), warning('4', 'moderate')] },
    );
    expect(items.map((item) => `${item.level} ${item.kind} ${item.name}`)).toEqual([
      'critical node c', 'critical stack blog', 'critical warning type-3',
      'unknown node b', 'unknown stack shop',
      'warning node a', 'warning warning type-4',
      'low warning type-1',
      'seen warning type-2',
    ]);
  });

  it('lists what is wrong with scheduled backups as critical, after the stacks that failed', () => {
    const backedUp = (name: string, kind: BackupAttentionKind | null) =>
      ({ ...stack(name, 'active'), backups: { attention: kind && { kind, reason: `${kind} here\noutput` } } }) as Stack;
    const items = attention(
      [node('a', 'unknown')],
      [backedUp('wiki', 'unreadable'), backedUp('shop', 'failed'), backedUp('mail', 'not-started'), backedUp('blog', null),
        { ...stack('hand', 'active'), backups: null }, stack('web', 'failed')],
      null,
    );
    expect(items.map((item) => `${item.level} ${item.id} ${item.status}`)).toEqual([
      'critical stack/id-web failed',
      'critical backup/id-mail not-started', 'critical backup/id-shop failed', 'critical backup/id-wiki unreadable',
      'unknown node/a unknown',
    ]);
    expect(items[1].detail).toBe('not-started here');
  });

  it('lists the warnings themselves as unknown when Incus could not be asked', () => {
    const items = attention([], [], { status: 'unknown', reason: 'Incus could not be reached', warnings: [] });
    expect(items).toMatchObject([{ kind: 'warnings', level: 'unknown', detail: 'Incus could not be reached' }]);
  });
});
