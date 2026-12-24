import { ChangeDetectionStrategy, Component, computed, effect, inject, input, output, signal, untracked } from '@angular/core';

import { apiErrorMessage, apiProblems } from '../../core/api-error';
import { Backup, RestoreSpool } from '../../core/api-types';
import { t } from '../../core/i18n';
import { formatAbsolute } from '../../shared/format';
import { CORRAL_UI, ToastService } from '../../shared/ui';
import { BackupFeed } from './backup-feed';
import { unknownSpool } from './restore-map';
import { SpoolNoticeComponent } from './spool-notice.component';

/** Verifying a backup by hand (ADR 0020): what it does, and why it cannot be done now. */
@Component({
  selector: 'corral-verify-dialog',
  imports: [SpoolNoticeComponent, ...CORRAL_UI],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'contents' },
  template: `
    <corral-dialog [heading]="heading()" [open]="!!backup()" [busy]="starting()" (closed)="closed.emit()">
      @if (backup(); as b) {
        <div class="flex flex-col gap-2 text-small">
          <p>{{ t().backups.history.verifyExplain }}</p>
          <p>{{ t().backups.history.verifyStack }}</p>
        </div>
        @if (error() && !onlySpool()) {
          <corral-alert tone="danger">
            <span>{{ error() }}</span>
            @for (problem of problems(); track $index) {
              <p class="basis-full break-words"><code>{{ problem }}</code></p>
            }
          </corral-alert>
        }
        @if (spool(); as s) {
          <corral-spool-notice [spool]="s" [risk]="t().backups.history.verifySpoolRisk"
                               [acceptLabel]="t().backups.history.verifyAcceptSpool" [(accepted)]="accept" />
        }
        <div class="flex justify-end gap-2">
          <button corralButton type="button" [disabled]="starting()" (click)="closed.emit()">{{ t().common.cancel }}</button>
          <button corralButton="primary" type="button" [busy]="starting()" [disabled]="starting() || (!!spool() && !accept())" (click)="start(b)">
            {{ starting() ? t().backups.history.verifyStarting : t().backups.history.verifyConfirm }}
          </button>
        </div>
      }
    </corral-dialog>
  `,
})
export class VerifyDialogComponent {
  private readonly toasts = inject(ToastService);
  protected readonly t = t;

  /** The backup to verify. null: the dialog is closed. */
  readonly backup = input.required<Backup | null>();
  readonly feed = input.required<BackupFeed>();
  readonly closed = output<void>();

  protected readonly starting = signal(false);
  protected readonly error = signal('');
  protected readonly problems = signal<string[]>([]);
  protected readonly spool = signal<RestoreSpool | null>(null);
  protected readonly accept = signal(false);
  /** That is all the refusal said, so the notice's own words stand in for the API's. */
  protected readonly onlySpool = computed(() => this.spool() !== null && this.problems().length <= 1);
  protected readonly heading = computed(() => {
    const backup = this.backup();
    return backup ? t().backups.history.verifyHeading(backup.stack, formatAbsolute(backup.created_at)) : '';
  });

  constructor() {
    effect(() => {
      this.backup();
      untracked(() => this.clear());
    });
  }

  protected async start(backup: Backup): Promise<void> {
    const accepted = this.spool() !== null && this.accept();
    this.starting.set(true);
    this.error.set('');
    this.problems.set([]);
    try {
      await this.feed().verify(backup, accepted);
      this.toasts.show(t().backups.history.verifyStarted);
      this.closed.emit();
    } catch (error) {
      this.error.set(apiErrorMessage(error, t().backups.history.verifyRequestFailed));
      this.problems.set(apiProblems(error));
      this.spool.set(unknownSpool(error));
    } finally {
      this.starting.set(false);
    }
  }

  private clear(): void {
    this.error.set('');
    this.problems.set([]);
    this.spool.set(null);
    this.accept.set(false);
  }
}
