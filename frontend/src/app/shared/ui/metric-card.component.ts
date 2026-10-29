import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';

import { usageLevel } from '../format';

export type MetricState = 'ok' | 'loading' | 'partial' | 'stale' | 'nodata';

const BAR: Record<string, string> = {
  normal: 'bg-accent',
  warning: 'bg-warning',
  critical: 'bg-danger',
};

/**
 * MetricCard (docs/design.md): a label and its share, "used of total", a bar coloured by
 * threshold (75 %, 90 %), and a line of meta. Its states: loading (skeleton), partial (not
 * every member answered), stale (an old reading, greyed), and no data (a dash and a striped
 * bar, never a 0).
 */
@Component({
  selector: 'corral-metric-card',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    @if (state() === 'loading') {
      <div class="flex flex-col gap-2.5" aria-busy="true">
        <span class="text-meta text-muted">{{ label() }}</span>
        <div class="corral-skeleton h-8 w-2/3 rounded-control bg-sunken"></div>
        <div class="h-1.5 rounded-full bg-sunken"></div>
        <div class="corral-skeleton h-3 w-1/2 rounded-control bg-sunken"></div>
      </div>
    } @else {
      <div class="flex items-baseline justify-between gap-2">
        <span class="text-small text-muted">{{ label() }}</span>
        <span class="font-mono text-meta" [class]="shareClass()">{{ shareLabel() }}</span>
      </div>
      @if (state() === 'nodata') {
        <p class="text-metric text-muted">—</p>
        <div class="corral-no-data h-1.5 rounded-full"></div>
      } @else {
        <p class="text-metric" [class.text-muted]="state() === 'stale'" [class.text-ink]="state() !== 'stale'">
          {{ value() }} <span class="text-body font-normal text-muted">{{ of() }}</span>
        </p>
        @if (share() !== null) {
          <div class="h-1.5 overflow-hidden rounded-full bg-sunken" role="img" [attr.aria-label]="label() + ': ' + shareLabel()">
            <div class="h-full" [class]="barClass()" [style.width.%]="percent()"></div>
          </div>
        }
        <ng-content />
      }
      @if (note()) {
        <p class="text-meta" [class.text-warning]="warnNote()" [class.text-muted]="!warnNote()">{{ note() }}</p>
      }
    }
  `,
  host: {
    class: 'flex min-w-0 flex-col gap-2.5 rounded-card border border-line p-4',
    '[class.bg-surface]': "state() !== 'stale'",
    '[class.bg-canvas]': "state() === 'stale'",
  },
})
export class MetricCardComponent {
  readonly label = input.required<string>();
  readonly value = input<string>('—');
  readonly of = input<string>('');
  /** 0..1, or null when the metric has no total to be a share of. */
  readonly share = input<number | null>(null);
  readonly shareText = input<string>('');
  readonly note = input<string>('');
  readonly state = input<MetricState>('ok');

  private readonly level = computed(() => usageLevel(this.share()));
  protected readonly percent = computed(() => Math.min(100, (this.share() ?? 0) * 100));
  protected readonly shareLabel = computed(() => {
    if (this.shareText()) {
      return this.shareText();
    }
    const share = this.share();
    return share === null ? '' : `${Math.round(share * 100)} %`;
  });
  protected readonly barClass = computed(() =>
    this.state() === 'stale' ? 'bg-line-strong' : BAR[this.level()],
  );
  protected readonly shareClass = computed(() =>
    this.level() === 'critical' ? 'text-danger' : this.level() === 'warning' ? 'text-warning' : 'text-muted',
  );
  protected readonly warnNote = computed(
    () => this.state() === 'partial' || this.state() === 'stale' || this.level() !== 'normal',
  );
}
