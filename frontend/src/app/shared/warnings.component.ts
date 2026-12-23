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
 * One Incus warning: its severity, what it says, where and how often, and "mark as seen" for an
 * operator. Its three parts are the row's own children (`contents`), so the list that holds it
 * lays them out: the warnings list as a flex row, the dashboard's attention list as a grid.
 */
@Component({
  selector: 'corral-warning-row',
  imports: [RouterLink, ...CORRAL_UI],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'contents' },
  template: `
    @let w = warning();
    <corral-badge [tone]="severity().tone">{{ severity().label }}</corral-badge>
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
      <button corralButton="ghost" size="sm" type="button" [busy]="busy()" [disabled]="busy()"
              (click)="acknowledge()">{{ t().ui.warnings.markSeen }}</button>
    }
  `,
})
export class WarningRowComponent {
  private readonly api = inject(ApiService);
  private readonly toasts = inject(ToastService);
  protected readonly auth = inject(AuthService);

  readonly warning = input.required<IncusWarning>();
  /** Off on an instance's own page, where the entity is the page. */
  readonly showEntity = input(true);
  readonly changed = output<WarningsView>();

  protected readonly busy = signal(false);
  protected readonly t = t;

  protected severity() {
    const severity = this.warning().severity;
    const level = severity in SEVERITY ? severity : 'low';
    return { tone: SEVERITY[level], label: t().ui.warnings[level] };
  }

  protected async acknowledge(): Promise<void> {
    this.busy.set(true);
    try {
      this.changed.emit(await this.api.acknowledgeWarning(this.warning().uuid));
    } catch (error) {
      this.toasts.show(apiErrorMessage(error, t().common.incusRefused), 'danger');
    } finally {
      this.busy.set(false);
    }
  }

  protected when(at: string): string {
    return formatWhen(at);
  }

  protected absolute(at: string): string {
    return formatAbsolute(at);
  }
}

/**
 * Incus's own warnings (`/1.0/warnings`), worst first. An operator marks one as seen; it stays
 * listed, dimmed, until Incus resolves it.
 */
@Component({
  selector: 'corral-warnings',
  imports: [WarningRowComponent, ...CORRAL_UI],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <ul class="divide-y divide-line-soft">
      @for (w of pages.items(); track w.uuid) {
        <li class="flex flex-wrap items-start gap-3 py-2.5" [class.opacity-60]="w.status === 'acknowledged'">
          <corral-warning-row [warning]="w" [showEntity]="showEntity()" (changed)="changed.emit($event)" />
        </li>
      }
    </ul>
    <corral-pager [pages]="pages" [label]="t().ui.warnings.pages" />
  `,
})
export class WarningsComponent {
  readonly warnings = input.required<IncusWarning[]>();
  /** Off on an instance's own page, where the entity is the page. */
  readonly showEntity = input(true);
  readonly changed = output<WarningsView>();
  protected readonly pages = new Pages(this.warnings);
  protected readonly t = t;
}
