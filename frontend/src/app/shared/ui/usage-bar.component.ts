import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';

import { usageLevel } from '../format';

/**
 * ResourceUsageBar (docs/design.md): a label, "share · used of total", and a bar coloured by the
 * 75 % and 90 % thresholds. Without a limit the bar is striped and says "sin límite"; without
 * a reading, "Sin datos". Neither is drawn as an empty bar.
 */
@Component({
  selector: 'corral-usage-bar',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="flex items-baseline justify-between gap-3 text-small">
      <span class="text-ink">{{ label() }}</span>
      <span [class]="textClass()">{{ detail() }}</span>
    </div>
    @if (share() === null) {
      <div class="corral-no-data h-1.5 rounded-full"></div>
    } @else {
      <div class="h-1.5 overflow-hidden rounded-full bg-sunken" role="img" [attr.aria-label]="label() + ': ' + detail()">
        <div class="h-full" [class]="barClass()" [style.width.%]="percent()"></div>
      </div>
    }
  `,
  host: { class: 'flex flex-col gap-1.5' },
})
export class UsageBarComponent {
  readonly label = input.required<string>();
  /** 0..1; null when there is no limit or no reading (say which in `detail`). */
  readonly share = input<number | null>(null);
  readonly detail = input<string>('');

  private readonly level = computed(() => usageLevel(this.share()));
  protected readonly percent = computed(() => Math.min(100, (this.share() ?? 0) * 100));
  protected readonly barClass = computed(
    () => ({ normal: 'bg-accent', warning: 'bg-warning', critical: 'bg-danger' })[this.level()],
  );
  protected readonly textClass = computed(() =>
    this.share() === null
      ? 'text-muted'
      : ({ normal: 'text-ink', warning: 'text-warning', critical: 'text-danger' })[this.level()],
  );
}
