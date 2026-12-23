import { signal } from '@angular/core';

import { apiErrorMessage } from '../../core/api-error';
import { Backup, BackupsView } from '../../core/api-types';
import { ApiService } from '../../core/api.service';
import { t } from '../../core/i18n';
import { Polled } from '../../core/polled';

export { POLL_MS } from '../../core/polled';

export type BackupApi = Pick<ApiService, 'backups' | 'stackBackups' | 'checkStackBackup'>;

/**
 * One stack's backups, or every stack's, read again while one is being made or checked.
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
    super(
      () => {
        const name = stack();
        return name ? api.stackBackups(name) : api.backups();
      },
      (view) => view.backups.some((b) => b.status === 'running' || b.checking),
      () => t().backups.history.readFailed,
      settled,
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

  private mark(id: string, asked: boolean): void {
    this.asked.update((ids) => new Set(asked ? [...ids, id] : [...ids].filter((other) => other !== id)));
  }
}

export function checkable(backup: Backup): boolean {
  return backup.status === 'stored' || backup.status === 'readable';
}
