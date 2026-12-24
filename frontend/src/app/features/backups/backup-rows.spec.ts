import { Backup } from '../../core/api-types';
import { lostWith, problem } from './backup-rows';

const backup = (id: string, day: number, more: Partial<Backup> = {}): Backup =>
  ({
    id, stack: 'shop', stack_deleted: false, status: 'stored', deletable: true, error: null, operation: 7,
    created_at: `2026-12-${day}T03:00:00+00:00`, ...more,
  }) as Backup;

describe('what the deletion of a backup takes', () => {
  const old = backup('old', 10);
  const latest = backup('latest', 12, { status: 'readable' });

  it('says when it is the newest complete one, whatever the order of the list', () => {
    expect(lostWith(latest, [old, latest])).toBe('newest');
    expect(lostWith(old, [old, latest])).toBeNull();
    expect(lostWith(old, [old, { ...latest, status: 'verified' }])).toBeNull();
  });

  it('counts only complete backups of the same stack', () => {
    const others = [
      backup('failed', 13, { status: 'failed' }), backup('going', 14, { status: 'deleting' }),
      backup('blog', 15, { stack: 'blog' }), backup('before', 16, { stack_deleted: true }),
    ];
    expect(lostWith(latest, [...others, latest])).toBe('only');
    expect(lostWith(others[0], [...others, latest])).toBeNull();
  });
});

describe('the error on a backup row', () => {
  const output = 'pre in db exited 1\npg_dump: error: connection refused';

  it('keeps the first line and says which operation has the rest', () => {
    expect(problem(backup('b', 10, { status: 'failed', error: output }))).toEqual({ kind: 'failed', line: 'pre in db exited 1', rest: 7 });
    expect(problem(backup('b', 10, { status: 'failed', error: 'no space\n' }))).toEqual({ kind: 'failed', line: 'no space', rest: null });
  });

  it('does not call a complete backup failed, nor one whose deletion failed', () => {
    expect(problem(backup('b', 10, { error: 'forget: exit 11' }))?.kind).toBe('later');
    expect(problem(backup('b', 10, { status: 'deleting', error: 'forget: exit 11' }))?.kind).toBe('delete');
  });
});
