import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';

/**
 * A small line of recent values, drawn in SVG. A gap where a value is unknown: an unknown point
 * is never drawn as zero (ADR 0005). `max` fixes the top (a limit); otherwise the highest value.
 */
@Component({
  selector: 'corral-sparkline',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <svg viewBox="0 0 100 30" preserveAspectRatio="none" class="h-8 w-full" role="img"
         [attr.aria-label]="label()">
      @for (path of paths(); track $index) {
        <path [attr.d]="path.line" [class]="'fill-none ' + stroke()" stroke-width="2"
              vector-effect="non-scaling-stroke" stroke-linejoin="round" />
      }
      @for (path of secondPaths(); track $index) {
        <path [attr.d]="path.line" [class]="'fill-none ' + stroke()" stroke-width="2"
              stroke-dasharray="4 3" vector-effect="non-scaling-stroke" stroke-linejoin="round" />
      }
    </svg>
  `,
  host: { class: 'block' },
})
export class SparklineComponent {
  readonly values = input.required<(number | null)[]>();
  /** A second series drawn dashed in the same colour (network tx beside rx). */
  readonly second = input<(number | null)[]>([]);
  readonly max = input<number | null>(null);
  readonly label = input<string>('');
  /** The data series' colour (docs/design.md, "Series de datos"). */
  readonly series = input<'cpu' | 'memory' | 'storage' | 'net'>('cpu');

  protected readonly stroke = computed(
    () =>
      ({
        cpu: 'stroke-chart-cpu',
        memory: 'stroke-chart-memory',
        storage: 'stroke-chart-storage',
        net: 'stroke-chart-net',
      })[this.series()],
  );

  private readonly top = computed(() => {
    const known = [...this.values(), ...this.second()].filter((v): v is number => v != null);
    return this.max() ?? Math.max(...known, 0);
  });

  protected readonly paths = computed(() => this.draw(this.values()));
  protected readonly secondPaths = computed(() => this.draw(this.second()));

  private draw(values: (number | null)[]) {
    const top = this.top();
    if (!values.length || top <= 0) {
      return [];
    }
    const step = values.length > 1 ? 100 / (values.length - 1) : 100;
    const runs: { x: number; y: number }[][] = [];
    let run: { x: number; y: number }[] = [];
    values.forEach((value, index) => {
      if (value == null) {
        if (run.length) {
          runs.push(run);
        }
        run = [];
        return;
      }
      run.push({ x: index * step, y: 30 - Math.min(1, value / top) * 28 - 1 });
    });
    if (run.length) {
      runs.push(run);
    }
    return runs.map((points) => ({
      line: points.map((p, i) => `${i ? 'L' : 'M'}${p.x.toFixed(2)},${p.y.toFixed(2)}`).join(' '),
    }));
  }
}
