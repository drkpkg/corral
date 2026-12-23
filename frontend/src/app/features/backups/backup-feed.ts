import { signal } from '@angular/core';

import { apiErrorMessage } from '../../core/api-error';
import { Backup, BackupsView } from '../../core/api-types';
import { ApiService } from '../../core/api.service';
import { t } from '../../core/i18n';

export const POLL_MS = 1500;

export type BackupApi = Pick<ApiService, 'backups' | 'stackBackups' | 'checkStackBackup'>;

/**
 * One stack's backups, or every stack's, read again while one is being made or checked.
 */
export class BackupFeed {
  readonly view = signal<BackupsView | null>(null);
  readonly error = signal('');
  /** The backups whose check has been asked for and not answered yet. */
  readonly asked = signal<ReadonlySet<string>>(new Set());

  private timer: ReturnType<typeof setTimeout> | undefined;
  private round = 0;
  private busy = false;

  constructor(
    private readonly api: BackupApi,
    private readonly stack: () => string | null,
    /** What was running or being checked has finished. */
    private readonly settled: () => void = () => {},
  ) {}

  async reload(): Promise<void> {
    const round = ++this.round;
    clearTimeout(this.timer);
    try {
      const stack = this.stack();
      const view = await (stack ? this.api.stackBackups(stack) : this.api.backups());
      if (round !== this.round) {
        return;
      }
      this.view.set(view);
      this.error.set('');
    } catch (error) {
      if (round !== this.round) {
        return;
      }
      this.error.set(apiErrorMessage(error, t().backups.history.readFailed));
    }
    const view = this.view();
    const busy = !!view?.backups.some((b) => b.status === 'running' || b.checking);
    if (busy || !view) {
      this.timer = setTimeout(() => void this.reload(), POLL_MS);
    }
    if (this.busy && !busy) {
      this.settled();
    }
    this.busy = busy;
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

  stop(): void {
    this.round++;
    clearTimeout(this.timer);
  }

  private mark(id: string, asked: boolean): void {
    this.asked.update((ids) => new Set(asked ? [...ids, id] : [...ids].filter((other) => other !== id)));
  }
}

export function checkable(backup: Backup): boolean {
  return backup.status === 'stored' || backup.status === 'readable';
}
