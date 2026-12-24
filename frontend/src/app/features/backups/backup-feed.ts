import { signal } from '@angular/core';

import { apiErrorMessage } from '../../core/api-error';
import { Backup, BackupsView } from '../../core/api-types';
import { ApiService } from '../../core/api.service';
import { t } from '../../core/i18n';
import { Polled } from '../../core/polled';
import { deletionFailed } from './backup-rows';
import { DueReads } from './due-reads';

export { POLL_MS } from '../../core/polled';

export type BackupApi = Pick<
  ApiService,
  'backups' | 'stackBackups' | 'checkStackBackup' | 'verifyStackBackup' | 'deleteStackBackup'
>;

/**
 * One stack's backups, or every stack's, read again while one is being made, checked, verified or
 * deleted, and when a run of its schedule is due.
 */
export class BackupFeed extends Polled<BackupsView> {
  /** The backups whose check has been asked for and not answered yet. */
  readonly asked = signal<ReadonlySet<string>>(new Set());

  constructor(
    private readonly api: BackupApi,
    stack: () => string | null,
    /** What was running or being checked has finished. */
    settled: () => void = () => {},
  ) {
    const due = new DueReads();
    super(
      () => {
        const name = stack();
        return name ? api.stackBackups(name) : api.backups();
      },
      changing,
      () => t().backups.history.readFailed,
      settled,
      (view) => due.wait(view.schedule, Date.now()),
    );
  }

  /** False when the server refused; the reason is in `error`. */
  async check(backup: Backup): Promise<boolean> {
    this.mark(backup.id, true);
    this.error.set('');
    try {
      await this.api.checkStackBackup(backup.id);
      await this.reload();
      return true;
    } catch (error) {
      this.error.set(apiErrorMessage(error, t().backups.history.checkRequestFailed));
      return false;
    } finally {
      this.mark(backup.id, false);
    }
  }

  /** Rejects with the refusal, which can be one to accept: that is the dialog's to show. */
  async verify(backup: Backup, acceptUnknownSpool: boolean): Promise<void> {
    await this.api.verifyStackBackup(backup.id, acceptUnknownSpool);
    await this.reload();
  }

  /** '' when the deletion started, or why it did not: that belongs in the dialog that asked. */
  async remove(backup: Backup): Promise<string> {
    try {
      await this.api.deleteStackBackup(backup.id);
    } catch (error) {
      return apiErrorMessage(error, t().backups.history.deleteRequestFailed);
    }
    await this.reload();
    return '';
  }

  private mark(id: string, asked: boolean): void {
    this.asked.update((ids) => new Set(asked ? [...ids, id] : [...ids].filter((other) => other !== id)));
  }
}

/**
 * Something here ends by itself soon. A deletion that failed does not, though its backup is still
 * `deleting`, and neither do a run that is refused
 * and a temporary copy whose removal failed.
 */
export function changing(view: BackupsView): boolean {
  const { running, waiting } = view.schedule ?? {};
  return (
    !!running ||
    (!!waiting && !waiting.refused) ||
    (!!view.copy && view.copy.status !== 'left') ||
    view.backups.some(
      (b) => b.status === 'running' || b.checking || b.verifying || (b.status === 'deleting' && !deletionFailed(b)),
    )
  );
}
