import { Backup } from '../../core/api-types';
import { firstLine } from '../../shared/format';

/** All of it is on its target. */
export function complete(backup: Pick<Backup, 'status'>): boolean {
  return backup.status === 'stored' || backup.status === 'readable' || backup.status === 'verified';
}

/** Its deletion was asked for and ended without removing it. An admin can ask again. */
export function deletionFailed(backup: Pick<Backup, 'status' | 'deletable'>): boolean {
  return backup.status === 'deleting' && backup.deletable;
}

export interface BackupProblem {
  /** `later`: the backup is complete, and a step after it failed. `delete`: its deletion failed. */
  readonly kind: 'failed' | 'later' | 'delete';
  readonly line: string;
  /** The operation that holds the lines left out; null when there are none. */
  readonly rest: number | null;
}

/** The first line of a backup's error: a `pre` command's output can be thousands of characters. */
export function problem(backup: Pick<Backup, 'status' | 'deletable' | 'error' | 'operation'>): BackupProblem | null {
  const error = backup.error?.trim();
  if (!error) {
    return null;
  }
  const line = firstLine(error);
  const kind = complete(backup) ? 'later' : backup.status === 'deleting' ? 'delete' : 'failed';
  return { kind, line, rest: line === error ? null : backup.operation };
}

/**
 * What its deletion takes from the stack: its `only` complete backup, or its `newest`. null: there
 * is a newer one, or this one was not complete. A stack made again under the name of a deleted one
 * is another stack.
 */
export function lostWith(backup: Backup, all: readonly Backup[]): 'only' | 'newest' | null {
  if (!complete(backup)) {
    return null;
  }
  const others = all.filter(
    (other) =>
      other.id !== backup.id && other.stack === backup.stack && other.stack_deleted === backup.stack_deleted && complete(other),
  );
  if (!others.length) {
    return 'only';
  }
  const taken = Date.parse(backup.created_at);
  return others.every((other) => Date.parse(other.created_at) < taken) ? 'newest' : null;
}
