import { ChangeDetectionStrategy, Component, inject, input, output, signal } from '@angular/core';
import { RouterLink } from '@angular/router';

import { apiErrorMessage } from '../core/api-error';
import { IncusWarning, WarningsView } from '../core/api-types';
import { ApiService } from '../core/api.service';
import { AuthService } from '../core/auth.service';
import { t } from '../core/i18n';
import { formatAbsolute, formatWhen } from './format';
import { CORRAL_UI, Pages, ToastService } from './ui';

const SEVERITY: Record<string, 'danger' | 'warning' | 'neutral'> = { high: 'danger', moderate: 'warning', low: 'neutral' };

/**
 * Incus's own warnings (`/1.0/warnings`), worst first. An operator marks one as seen; it stays
 * listed, dimmed, until Incus resolves it.
 */
@Component({
  selector: 'corral-warnings',
  imports: [RouterLink, ...CORRAL_UI],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <ul class="divide-y divide-line-soft">
      @for (w of pages.items(); track w.uuid) {
        <li class="flex flex-wrap items-start gap-3 py-2.5" [class.opacity-60]="w.status === 'acknowledged'">
          <corral-badge [tone]="severity(w).tone">{{ severity(w).label }}</corral-badge>
          <div class="flex min-w-0 flex-1 flex-col">
            <span class="text-small font-medium">{{ w.type }}</span>
            <span class="text-meta text-muted break-words">{{ w.message }}</span>
            <span class="text-meta text-muted">
              @if (showEntity() && w.entity) {
                @if (w.entity.kind === 'instance' && w.entity.project) {
                  <a [routerLink]="['/instances', w.entity.project, w.entity.name]" class="font-mono text-accent hover:underline">{{ w.entity.name }}</a> ·
                } @else {
                  <span class="font-mono">{{ w.entity.kind }} {{ w.entity.name }}</span> ·
                }
              }
              @if (w.member) { <span class="font-mono">{{ w.member }}</span> · }
              {{ t().ui.warnings.times(w.count) }} ·
              <time [attr.datetime]="w.last_seen_at" [title]="absolute(w.last_seen_at)">{{ when(w.last_seen_at) }}</time>
              @if (w.status === 'acknowledged') { · {{ t().ui.warnings.seen }} }
            </span>
          </div>
          @if (w.status === 'new' && auth.can('operator')) {
            <button corralButton="ghost" size="sm" type="button" [busy]="busy() === w.uuid" [disabled]="!!busy()"
                    (click)="acknowledge(w)">{{ t().ui.warnings.markSeen }}</button>
          }
        </li>
      }
    </ul>
    <corral-pager [pages]="pages" [label]="t().ui.warnings.pages" />
  `,
})
export class WarningsComponent {
  private readonly api = inject(ApiService);
  private readonly toasts = inject(ToastService);
  protected readonly auth = inject(AuthService);

  readonly warnings = input.required<IncusWarning[]>();
  /** Off on an instance's own page, where the entity is the page. */
  readonly showEntity = input(true);
  readonly changed = output<WarningsView>();
  protected readonly pages = new Pages(this.warnings);

  protected readonly busy = signal('');
  protected readonly t = t;

  protected severity(w: IncusWarning) {
    const level = w.severity in SEVERITY ? (w.severity as 'high' | 'moderate' | 'low') : 'low';
    return { tone: SEVERITY[level], label: t().ui.warnings[level] };
  }

  protected async acknowledge(w: IncusWarning): Promise<void> {
    this.busy.set(w.uuid);
    try {
      this.changed.emit(await this.api.acknowledgeWarning(w.uuid));
    } catch (error) {
      this.toasts.show(apiErrorMessage(error, t().common.incusRefused), 'danger');
    } finally {
      this.busy.set('');
    }
  }

  protected when(at: string): string {
    return formatWhen(at);
  }

  protected absolute(at: string): string {
    return formatAbsolute(at);
  }
}
