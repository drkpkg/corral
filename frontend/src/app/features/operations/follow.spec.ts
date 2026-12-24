import { Operation, OperationKind } from '../../core/api-types';
import { beforeDeletion, chain, continuedFromStack, moveOnTo, ofBackups } from './follow';

const op = (changes: Partial<Operation>) => ({ kind: 'restore-import', status: 'completed', next: 8, ...changes }) as Operation;

describe('following a restore', () => {
  it('goes on to the next operation once the one it watched completes', () => {
    expect(moveOnTo(op({}), true)).toBe(8);
    expect(moveOnTo(op({ status: 'running' }), true)).toBeNull();
    expect(moveOnTo(op({ next: null }), true)).toBeNull();
  });

  it('stays on an operation that had already ended when it was opened', () => {
    expect(moveOnTo(op({}), false)).toBeNull();
  });

  it('never goes on from an import that failed or whose result is unknown', () => {
    expect(moveOnTo(op({ status: 'failed' }), true)).toBeNull();
    expect(moveOnTo(op({ status: 'unknown' }), true)).toBeNull();
  });

  it('sends an unfinished restore to the stack page, unless another operation took it up', () => {
    expect(continuedFromStack(op({ status: 'failed', next: null }))).toBe(true);
    expect(continuedFromStack(op({ kind: 'restore', status: 'unknown', next: null }))).toBe(true);
    expect(continuedFromStack(op({ status: 'failed' }))).toBe(false);
    expect(continuedFromStack(op({ kind: 'restore-clear', next: null }))).toBe(false);
    expect(continuedFromStack(op({ kind: 'apply', next: null }))).toBe(false);
  });
});

describe('where an operation belongs', () => {
  it('is the backups page for what also runs once the stack is gone', () => {
    const those: OperationKind[] = ['apply', 'delete', 'backup', 'backup-store', 'backup-check', 'backup-prune', 'backup-forget', 'backup-verify', 'verify-clear', 'restore-import', 'restore', 'restore-clear'];
    expect(those.filter((kind) => ofBackups({ kind }))).toEqual(['backup-prune', 'backup-forget', 'verify-clear']);
  });

  it('is the deletion while its last backup is made, also for the verification in it', () => {
    const verify = op({ kind: 'backup-verify', deletion: 'p1', verification: 'v1' });
    expect(beforeDeletion(verify)).toBe(true);
    expect(chain(verify)).toBe('deletion');
    expect(beforeDeletion(op({ kind: 'delete', deletion: 'p1' }))).toBe(false);
    expect(beforeDeletion(op({ kind: 'backup' }))).toBe(false);
    expect(chain(op({ kind: 'backup-verify', verification: 'v1' }))).toBe('verification');
  });
});
