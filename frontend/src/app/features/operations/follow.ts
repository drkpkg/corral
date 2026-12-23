import { Operation } from '../../core/api-types';

/**
 * The operation to go on to: the next one of the same restore, once this one completed while the
 * page was following it. An operation opened after it ended stays on screen, with a link.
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
 * cleanup and the deletion of a backup also run for a stack that is gone.
 */
export function ofBackups(operation: Pick<Operation, 'kind'>): boolean {
  return operation.kind === 'backup-prune' || operation.kind === 'backup-forget';
}
