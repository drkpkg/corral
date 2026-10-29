import { ChangeDetectionStrategy, Component, Injectable, inject, signal } from '@angular/core';

import { t } from '../../core/i18n';

export interface Toast {
  readonly id: number;
  readonly message: string;
  readonly tone: 'success' | 'info' | 'danger';
}

const LIFETIME_MS = 5000;
const MAX = 3;

/**
 * Brief confirmations (docs/design.md, "Toast"): bottom left, at most three, gone after 5 s,
 * paused while hovered or focused. A toast is never the only way to an action, and an error
 * that asks for one is an alert on the page instead.
 */
@Injectable({ providedIn: 'root' })
export class ToastService {
  readonly toasts = signal<Toast[]>([]);
  private next = 0;
  private timers = new Map<number, ReturnType<typeof setTimeout>>();

  show(message: string, tone: Toast['tone'] = 'success'): void {
    const toast = { id: this.next++, message, tone };
    this.toasts.update((list) => [...list, toast].slice(-MAX));
    this.arm(toast.id);
  }

  dismiss(id: number): void {
    clearTimeout(this.timers.get(id));
    this.timers.delete(id);
    this.toasts.update((list) => list.filter((t) => t.id !== id));
  }

  pause(id: number): void {
    clearTimeout(this.timers.get(id));
  }

  arm(id: number): void {
    clearTimeout(this.timers.get(id));
    this.timers.set(id, setTimeout(() => this.dismiss(id), LIFETIME_MS));
  }
}

@Component({
  selector: 'corral-toasts',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="pointer-events-none fixed bottom-4 left-4 z-50 flex w-[min(24rem,calc(100vw-2rem))] flex-col gap-2" aria-live="polite">
      @for (toast of service.toasts(); track toast.id) {
        <div role="status" tabindex="-1"
             class="pointer-events-auto flex items-center gap-3 rounded-card bg-inverse px-4 py-3 text-small text-on-inverse shadow-raised"
             (mouseenter)="service.pause(toast.id)" (mouseleave)="service.arm(toast.id)"
             (focusin)="service.pause(toast.id)" (focusout)="service.arm(toast.id)">
          <span class="size-2 shrink-0 rounded-full" [class.bg-success-border]="toast.tone === 'success'"
                [class.bg-info-border]="toast.tone === 'info'" [class.bg-danger-border]="toast.tone === 'danger'"></span>
          <span class="flex-1">{{ toast.message }}</span>
          <button type="button" class="rounded-control px-1.5 text-on-inverse hover:bg-ink-soft" [attr.aria-label]="t().ui.closeToast"
                  (click)="service.dismiss(toast.id)">✕</button>
        </div>
      }
    </div>
  `,
})
export class ToastsComponent {
  protected readonly service = inject(ToastService);
  protected readonly t = t;
}
