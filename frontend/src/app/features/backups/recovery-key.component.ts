import { ChangeDetectionStrategy, Component, inject, input, output, signal } from '@angular/core';

import { apiErrorMessage } from '../../core/api-error';
import { RecoveryKeyState } from '../../core/api-types';
import { ApiService } from '../../core/api.service';
import { AuthService } from '../../core/auth.service';
import { t } from '../../core/i18n';
import { UNKNOWN, formatAbsolute } from '../../shared/format';
import { CORRAL_UI } from '../../shared/ui';

/** The key that reads encrypted backups without corral (ADR 0020). It is only ever saved to a file. */
@Component({
  selector: 'corral-recovery-key',
  imports: [...CORRAL_UI],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'flex flex-col gap-3' },
  template: `
    @if (error()) {
      <corral-alert tone="danger">{{ error() }}</corral-alert>
    }
    @if (!state().downloaded_at) {
      <corral-alert tone="warning" [heading]="t().backups.recoveryMissing">
        <span>{{ t().backups.recoveryWhy }}</span>
        @if (auth.can('admin')) {
          <button corralButton="primary" size="sm" type="button" class="ml-auto" [busy]="busy()" [disabled]="busy()" (click)="download()">
            {{ busy() ? t().backups.downloadingKey : t().backups.downloadKey }}
          </button>
        }
      </corral-alert>
    } @else {
      <corral-card [heading]="t().backups.recoveryKey">
        <div class="flex flex-wrap items-center gap-3 text-small">
          <p>{{ t().backups.recoveryDownloaded(absolute(state().downloaded_at), state().downloaded_by ?? dash) }}</p>
          @if (auth.can('admin')) {
            <button corralButton size="sm" type="button" class="ml-auto" [busy]="busy()" [disabled]="busy()" (click)="download()">
              {{ busy() ? t().backups.downloadingKey : t().backups.downloadKeyAgain }}
            </button>
          }
        </div>
      </corral-card>
    }
  `,
})
export class RecoveryKeyComponent {
  private readonly api = inject(ApiService);
  protected readonly auth = inject(AuthService);
  protected readonly t = t;
  protected readonly dash = UNKNOWN;

  readonly state = input.required<RecoveryKeyState>();
  readonly downloaded = output<void>();
  protected readonly busy = signal(false);
  protected readonly error = signal('');

  protected absolute(at: string | null): string {
    return formatAbsolute(at);
  }

  protected async download(): Promise<void> {
    this.busy.set(true);
    this.error.set('');
    try {
      const { recovery_key } = await this.api.recoveryKey();
      const url = URL.createObjectURL(new Blob([`${recovery_key}\n`], { type: 'text/plain' }));
      const link = document.createElement('a');
      link.href = url;
      link.download = 'corral-recovery-key.txt';
      link.click();
      setTimeout(() => URL.revokeObjectURL(url));
      this.downloaded.emit();
    } catch (error) {
      this.error.set(apiErrorMessage(error, t().backups.downloadFailed));
    } finally {
      this.busy.set(false);
    }
  }
}
