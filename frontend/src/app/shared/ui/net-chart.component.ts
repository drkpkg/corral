import { ChangeDetectionStrategy, Component, computed, input, signal } from '@angular/core';

import { t } from '../../core/i18n';
import { formatBitrate } from '../format';

const MID = 20;
const HALF = 19;

interface Point {
  readonly x: number;
  readonly y: number;
}

/** One area per run of known values, between the baseline and the line; an unknown is a gap. */
export function mirroredRuns(values: (number | null)[], top: number, sign: 1 | -1): { area: string; line: string }[] {
  if (!values.length || top <= 0) {
    return [];
  }
  const step = values.length > 1 ? 100 / (values.length - 1) : 100;
  const runs: Point[][] = [];
  let run: Point[] = [];
  values.forEach((value, index) => {
    if (value == null) {
      if (run.length) runs.push(run);
      run = [];
      return;
    }
    run.push({ x: index * step, y: MID - sign * Math.min(1, value / top) * HALF });
  });
  if (run.length) runs.push(run);
  return runs.map((points) => {
    // A lone known point still shows: a sliver half a step wide on each side.
    const drawn = points.length > 1 ? points : [
      { x: Math.max(0, points[0].x - step / 2), y: points[0].y },
      { x: Math.min(100, points[0].x + step / 2), y: points[0].y },
    ];
    const line = drawn.map((p, i) => `${i ? 'L' : 'M'}${p.x.toFixed(2)},${p.y.toFixed(2)}`).join(' ');
    const first = drawn[0].x.toFixed(2);
    const last = drawn[drawn.length - 1].x.toFixed(2);
    return { line, area: `M${first},${MID} ${line.replace(/^M/, 'L')} L${last},${MID} Z` };
  });
}

/**
 * Network traffic as a mirrored area chart (Netdata's and Grafana's in/out view): received above
 * the baseline, sent below, on one scale, so neither direction hides the other. Each direction
 * has its own colour and its own arrow and word, so colour is never the only cue. An unknown
 * sample is a gap, never zero. Pointing at the chart reads that moment back.
 */
@Component({
  selector: 'corral-net-chart',
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'flex flex-col gap-1' },
  template: `
    <div class="flex flex-wrap items-center gap-x-3 gap-y-0.5 text-meta text-ink-soft" aria-live="off">
      <span class="inline-flex items-center gap-1.5"><span class="size-2 rounded-full bg-chart-net"></span>↓ {{ shown().rx }} {{ t().ui.net.received }}</span>
      <span class="inline-flex items-center gap-1.5"><span class="size-2 rounded-full bg-chart-net-tx"></span>↑ {{ shown().tx }} {{ t().ui.net.sent }}</span>
      <span class="ml-auto text-muted">{{ shown().when }}</span>
    </div>
    <svg viewBox="0 0 100 40" preserveAspectRatio="none" class="h-14 w-full touch-none" role="img"
         [attr.aria-label]="summary()" (pointermove)="point($event)" (pointerleave)="hover.set(null)">
      @for (run of rxRuns(); track $index) {
        <path [attr.d]="run.area" class="fill-chart-net/20" />
        <path [attr.d]="run.line" class="fill-none stroke-chart-net" stroke-width="1.5"
              vector-effect="non-scaling-stroke" stroke-linejoin="round" />
      }
      @for (run of txRuns(); track $index) {
        <path [attr.d]="run.area" class="fill-chart-net-tx/20" />
        <path [attr.d]="run.line" class="fill-none stroke-chart-net-tx" stroke-width="1.5"
              vector-effect="non-scaling-stroke" stroke-linejoin="round" />
      }
      <line x1="0" x2="100" y1="20" y2="20" class="stroke-line-strong" stroke-width="1" vector-effect="non-scaling-stroke" />
      @if (hoverX() !== null) {
        <line [attr.x1]="hoverX()" [attr.x2]="hoverX()" y1="0" y2="40" class="stroke-ink-soft" stroke-width="1" vector-effect="non-scaling-stroke" />
      }
    </svg>
    <div class="flex justify-between text-meta text-muted">
      <span>{{ t().ui.net.peak }} ↓ {{ peak().rx }} · ↑ {{ peak().tx }}</span>
      <span>{{ window() }}</span>
    </div>
  `,
})
export class NetChartComponent {
  readonly rx = input.required<(number | null)[]>();
  readonly tx = input.required<(number | null)[]>();
  readonly label = input.required<string>();
  protected readonly t = t;
  /** Seconds between samples (the monitor's interval, ADR 0016). */
  readonly step = input(2);

  protected readonly hover = signal<number | null>(null);

  private readonly top = computed(() =>
    Math.max(0, ...[...this.rx(), ...this.tx()].filter((v): v is number => v != null)),
  );
  private readonly length = computed(() => Math.max(this.rx().length, this.tx().length));
  protected readonly rxRuns = computed(() => mirroredRuns(this.rx(), this.top(), 1));
  protected readonly txRuns = computed(() => mirroredRuns(this.tx(), this.top(), -1));

  protected readonly hoverX = computed(() => {
    const index = this.hover();
    const n = this.length();
    return index === null || n < 1 ? null : n > 1 ? (index * 100) / (n - 1) : 50;
  });

  protected readonly shown = computed(() => {
    const n = this.length();
    const index = this.hover() ?? n - 1;
    const ago = (n - 1 - index) * this.step();
    return {
      rx: formatBitrate(this.rx()[index] ?? null),
      tx: formatBitrate(this.tx()[index] ?? null),
      when: this.hover() === null ? t().format.now : ago < 60 ? t().format.secondsAgo(ago) : t().format.minutesAgo(Math.round(ago / 60)),
    };
  });

  protected readonly peak = computed(() => {
    const max = (values: (number | null)[]) => {
      const known = values.filter((v): v is number => v != null);
      return known.length ? Math.max(...known) : null;
    };
    return { rx: formatBitrate(max(this.rx())), tx: formatBitrate(max(this.tx())) };
  });

  protected readonly window = computed(() => {
    const seconds = Math.max(0, this.length() - 1) * this.step();
    return seconds >= 60 ? t().ui.net.lastMinutes(Math.round(seconds / 60)) : t().ui.net.lastSeconds(seconds);
  });

  protected readonly summary = computed(
    () => t().ui.net.summary(this.label(), this.shown().rx, this.shown().tx, this.peak().rx, this.peak().tx),
  );

  protected point(event: PointerEvent): void {
    const n = this.length();
    const rect = (event.currentTarget as SVGElement).getBoundingClientRect();
    if (n < 1 || rect.width <= 0) {
      return;
    }
    const share = Math.min(1, Math.max(0, (event.clientX - rect.left) / rect.width));
    this.hover.set(Math.round(share * (n - 1)));
  }
}
