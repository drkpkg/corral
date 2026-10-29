import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';

export type BadgeTone = 'accent' | 'success' | 'warning' | 'danger' | 'info' | 'neutral';

const TONES: Record<BadgeTone, string> = {
  accent: 'border-accent-border bg-accent-soft text-accent-strong',
  success: 'border-success-border bg-success-bg text-success',
  warning: 'border-warning-border bg-warning-bg text-warning',
  danger: 'border-danger-border bg-danger-bg text-danger',
  info: 'border-info-border bg-info-bg text-info',
  neutral: 'border-neutral-border bg-neutral-bg text-neutral',
};

/**
 * A short label beside a name: «Enterprise», «Vencida», «Desactivado».
 *
 * Not a status: a status has its own vocabulary and its dot (`corral-status-pill`). This is
 * the same shape without the dot, for facts that are not a lifecycle. Before it, each
 * screen drew its own, and three of them used a radius and a background that were never
 * tokens, so they rendered as bare text.
 *
 *   <corral-badge tone="failed">Vencida</corral-badge>
 */
@Component({
  selector: 'corral-badge',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `<ng-content />`,
  host: { '[class]': 'classes()' },
})
export class BadgeComponent {
  readonly tone = input<BadgeTone>('neutral');

  protected readonly classes = computed(
    () =>
      'inline-flex h-6 items-center rounded-control border px-2 text-meta font-medium whitespace-nowrap ' +
      TONES[this.tone()]
  );
}
