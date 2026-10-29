import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';

import { t } from '../../core/i18n';
import { formatBytes } from '../format';

/**
 * Booked and used against a pool's total (ADR 0008). An unknown value is drawn as unknown,
 * never as an empty bar: a pool whose booking could not be read is not a free pool.
 */
@Component({
  selector: 'corral-capacity-bar',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    @if (known()) {
      <div
        class="relative h-2 w-full overflow-hidden rounded-full bg-sunken"
        role="img"
        [attr.aria-label]="label()"
      >
        <div class="absolute inset-y-0 left-0 bg-accent-soft" [style.width.%]="bookedPercent()"></div>
        <div class="absolute inset-y-0 left-0 bg-accent" [style.width.%]="usedPercent()"></div>
      </div>
      <p class="mt-1 text-meta text-muted">{{ label() }}</p>
    } @else {
      <div class="h-2 w-full rounded-full border border-dashed border-unknown-border"></div>
      <p class="mt-1 text-meta text-unknown">{{ t().ui.capacityUnknown(reason()) }}</p>
    }
  `,
})
export class CapacityBarComponent {
  readonly total = input<number | null>(null);
  readonly used = input<number | null>(null);
  readonly booked = input<number | null>(null);
  readonly reason = input<string>('');
  protected readonly t = t;

  protected readonly known = computed(
    () => this.total() != null && this.used() != null && this.booked() != null && this.total()! > 0,
  );

  protected readonly usedPercent = computed(() => this.percent(this.used()));
  protected readonly bookedPercent = computed(() =>
    this.percent(Math.max(this.booked() ?? 0, this.used() ?? 0)),
  );

  protected readonly label = computed(
    () =>
      `usado ${formatBytes(this.used())} · reservado ${formatBytes(this.booked())} · ` +
      `total ${formatBytes(this.total())}`,
  );

  private percent(value: number | null): number {
    const total = this.total();
    if (value == null || !total) {
      return 0;
    }
    return Math.min(100, (value / total) * 100);
  }
}
