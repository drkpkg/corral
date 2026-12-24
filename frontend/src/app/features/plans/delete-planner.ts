import { signal } from '@angular/core';

import { apiErrorMessage, apiProblems } from '../../core/api-error';
import { LastBackupLevel } from '../../core/api-types';
import { ApiService } from '../../core/api.service';
import { t } from '../../core/i18n';
import { lastBackupOffers } from './last-backup';

/**
 * Asks for a stack's delete plan and holds the refusal, with the lower last backups it offers.
 * One is only asked for when the user chooses it (ADR 0020).
 */
export class DeletePlanner {
  readonly busy = signal(false);
  readonly error = signal('');
  readonly problems = signal<string[]>([]);
  readonly offers = signal<LastBackupLevel[]>([]);

  constructor(private readonly api: Pick<ApiService, 'plan'>) {}

  clear(): void {
    this.error.set('');
    this.problems.set([]);
    this.offers.set([]);
  }

  /** The new plan's id, or null when it was refused. Without a level, the manifest's is taken. */
  async plan(stack: string, level?: LastBackupLevel): Promise<string | null> {
    this.busy.set(true);
    this.clear();
    try {
      const plan = level && level !== 'verified'
        ? await this.api.plan(stack, 'delete', level)
        : await this.api.plan(stack, 'delete');
      return plan.id;
    } catch (error) {
      this.error.set(apiErrorMessage(error, t().plans.last.planFailed));
      this.problems.set(apiProblems(error));
      this.offers.set(lastBackupOffers(error));
      return null;
    } finally {
      this.busy.set(false);
    }
  }
}
