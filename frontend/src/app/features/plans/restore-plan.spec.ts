import { ClearPlan, RestorePlan } from '../../core/api-types';
import { effects, isRestoreKind, phases, readSpool } from './restore-plan';

const action = (summary: string, phase?: string) => ({ action: 'x', target: 'y', summary, timeout: 60, phase });

const PLAN = {
  kind: 'restore',
  volumes: [
    { to: 'data', name: 'shop-data', mode: 'replace' },
    { to: 'media', name: 'shop-media', mode: 'create' },
  ],
  secrets: [
    { name: 'db', state: 'set' }, { name: 'smtp', state: 'same' }, { name: 'old', state: 'only-in-backup' },
    { name: 'api', state: 'differs' },
  ],
  services: [{ service: 'web', stop: true, start: true }, { service: 'cron', stop: false, start: false }],
  actions: [action('import data', 'import'), action('stop web', 'swap'), action('import media', 'import'), action('start web', 'swap')],
} as unknown as RestorePlan;

describe('a restore plan', () => {
  it('names what is replaced, what is overwritten and what stops', () => {
    expect(effects(PLAN)).toEqual({
      replaced: ['shop-data'], created: ['shop-media'], secrets: ['db'], stopped: ['web'],
    });
  });

  it('lists the actions by phase and keeps the numbers of the order they run in', () => {
    const [importing, swapping] = phases(PLAN);
    expect(importing.phase).toBe('import');
    expect(importing.actions.map((a) => [a.number, a.action.summary])).toEqual([[1, 'import data'], [3, 'import media']]);
    expect(swapping.actions.map((a) => a.number)).toEqual([2, 4]);
  });

  it('leaves out a phase with nothing to do, as in a plan that continues after the import', () => {
    const continued = { ...PLAN, actions: [action('stop web', 'swap')] } as unknown as RestorePlan;
    expect(phases(continued).map((p) => p.phase)).toEqual(['swap']);
    expect(phases({ ...PLAN, actions: [] } as unknown as RestorePlan)).toEqual([]);
  });

  it('never lists an action of an unknown phase as one that runs while the stack does', () => {
    const odd = { ...PLAN, actions: [action('rename', 'later')] } as unknown as RestorePlan;
    expect(phases(odd).map((p) => p.phase)).toEqual(['swap']);
  });

  it('gives the space where Incus spools the archives only when it was read: the plan notes say the rest', () => {
    const spool = { member: 'node01', volume: 'corral/spool', needed: 4096, free: 1 << 30, accepted: false };
    expect(readSpool({ spool })?.free).toBe(1 << 30);
    // Free space that is 0 was read: it is not the unknown.
    expect(readSpool({ spool: { ...spool, free: 0 } })?.free).toBe(0);
    expect(readSpool({ spool: { ...spool, volume: null, free: null, accepted: true } })).toBeNull();
    // A plan that continues with everything imported spools nothing.
    expect(readSpool({ spool: { ...spool, needed: 0 } })).toBeNull();
    expect(readSpool({} as unknown as RestorePlan)).toBeNull();
  });

  it('gives a clear plan one list', () => {
    const clear = { kind: 'restore-clear', actions: [action('delete a'), action('delete b')] } as unknown as ClearPlan;
    expect(phases(clear)).toEqual([{ phase: null, actions: [{ number: 1, action: clear.actions[0] }, { number: 2, action: clear.actions[1] }] }]);
    expect(isRestoreKind(clear)).toBe(true);
    expect(isRestoreKind({ kind: 'apply' } as never)).toBe(false);
  });
});
