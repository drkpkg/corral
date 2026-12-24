import { Operation } from '../../core/api-types';

/**
 * The operation to go on to: the next one, once this one completed while the page was following it.
 * One that did not complete stays on screen with its error, and so does one opened after it ended;
 * both have a link.
 */
export function moveOnTo(operation: Operation, sawOpen: boolean): number | null {
  return sawOpen && operation.status === 'completed' && operation.next != null ? operation.next : null;
}

/** It imports or places a restore's volumes, so what it left is continued from the stack page. */
export function continuedFromStack(operation: Operation): boolean {
  return (operation.kind === 'restore-import' || operation.kind === 'restore') && operation.next == null;
}

/**
 * It works on a stack's backups and not on the stack, which may be deleted by then: the weekly
 * cleanup, the deletion of a backup and that of a temporary copy also run for a stack that is gone.
 */
export function ofBackups(operation: Pick<Operation, 'kind'>): boolean {
  return operation.kind === 'backup-prune' || operation.kind === 'backup-forget' || operation.kind === 'verify-clear';
}

/** A step of a deletion's last backup: nothing of the stack is deleted until all of them complete. */
export function beforeDeletion(operation: Pick<Operation, 'kind' | 'deletion'>): boolean {
  return !!operation.deletion && operation.kind !== 'delete';
}

/** What the operation after this one belongs to. A deletion can hold a verification. */
export function chain(
  operation: Pick<Operation, 'restore' | 'deletion' | 'verification'>,
): 'restore' | 'deletion' | 'verification' | 'other' {
  if (operation.restore) {
    return 'restore';
  }
  if (operation.deletion) {
    return 'deletion';
  }
  return operation.verification ? 'verification' : 'other';
}
