import { StackDeletion } from '../../core/api-types';

/**
 * What a stack's page says of its deletion. `backing-up`: its last backup is being made and nothing
 * is deleted yet. `stopped`: it ended before anything was deleted. `partial`: it did not finish,
 * and part of the stack may be gone.
 */
export type DeletionNotice = 'backing-up' | 'destroying' | 'stopped' | 'partial';

export function deletionNotice(deletion: Pick<StackDeletion, 'status' | 'destroying' | 'asked'> | null | undefined): DeletionNotice | null {
  if (!deletion || deletion.status === 'completed') {
    return null;
  }
  if (deletion.status === 'running') {
    return deletion.destroying || deletion.asked === 'none' ? 'destroying' : 'backing-up';
  }
  return deletion.destroying ? 'partial' : 'stopped';
}
