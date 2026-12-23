import { RestoreVolume, StackRestore, StackRestores, UnrecordedRestoreVolume } from '../../core/api-types';
import { hasContent, restoreEntries, running, volumeRows } from './stack-restores';

const volume = (name: string): RestoreVolume => ({ name, pool: 'corral', member: 'node01', size: '2GiB', used: 1024 });

const RESTORE = {
  id: 'r1',
  status: 'failed',
  volumes: [
    { role: 'data', from: 'data', kept: volume('corral-replaced-r1-0'), incoming: null },
    { role: 'cache', from: 'cache', kept: volume('corral-replaced-r1-1'), incoming: volume('corral-restore-r1-1') },
    { role: 'media', from: 'media', kept: null, incoming: null },
  ],
} as StackRestore;

describe("a stack's restores", () => {
  it('lists what each restore kept and what it left', () => {
    expect(volumeRows(RESTORE, 'ok').map((row) => [row.role, row.kind, row.volume?.name ?? null, row.state])).toEqual([
      ['data', 'kept', 'corral-replaced-r1-0', 'present'],
      ['cache', 'kept', 'corral-replaced-r1-1', 'present'],
      ['cache', 'left', 'corral-restore-r1-1', 'present'],
      ['media', null, null, 'gone'],
    ]);
  });

  it('never calls a volume gone when Incus did not answer', () => {
    const states = volumeRows(RESTORE, 'unknown').map((row) => row.state);
    expect(states).toEqual(['present', 'present', 'present', 'unknown']);
  });

  it('lists volumes without a record after the restores, under the restore their keys name', () => {
    const loose = (name: string, restore: string) => ({ ...volume(name), restore, role: 'data', kind: 'kept' }) as UnrecordedRestoreVolume;
    const view: StackRestores = {
      incus: 'ok', reason: null, restores: [RESTORE], unrecorded: [loose('a', 'r7'), loose('b', 'r9'), loose('c', 'r7')],
    };
    expect(restoreEntries(view).map((entry) => [entry.id, !!entry.restore, entry.rows.map((row) => row.volume?.name ?? null)])).toEqual([
      ['r1', true, ['corral-replaced-r1-0', 'corral-replaced-r1-1', 'corral-restore-r1-1', null]],
      ['r7', false, ['a', 'c']],
      ['r9', false, ['b']],
    ]);
  });

  it('shows the section for an unread Incus even with nothing recorded', () => {
    const empty: StackRestores = { incus: 'ok', reason: null, restores: [], unrecorded: [] };
    expect(hasContent(null)).toBe(false);
    expect(hasContent(empty)).toBe(false);
    expect(hasContent({ ...empty, incus: 'unknown', reason: 'timeout' })).toBe(true);
    expect(hasContent({ ...empty, restores: [RESTORE] })).toBe(true);
  });

  it('keeps reading only while a restore runs', () => {
    const view: StackRestores = { incus: 'ok', reason: null, restores: [RESTORE], unrecorded: [] };
    expect(running(view)).toBe(false);
    expect(running({ ...view, restores: [{ ...RESTORE, status: 'running' }] })).toBe(true);
  });
});
