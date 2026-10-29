import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';
import { RouterLink } from '@angular/router';

import { NodeRow } from '../../core/cluster.store';
import { t } from '../../core/i18n';
import { formatPercent } from '../../shared/format';
import { CORRAL_UI } from '../../shared/ui';

const BORDER: Record<string, string> = {
  degraded: 'border-warning-border',
  offline: 'border-danger-border',
  unknown: 'border-dashed border-unknown-border',
};

/**
 * NodeHealthCard (docs/design.md): a member's name and status, and CPU, memory and disk as
 * bars. `compact` is the dashboard's one-line version. A member corral could not read shows why
 * instead of bars.
 */
@Component({
  selector: 'corral-node-card',
  imports: [RouterLink, ...CORRAL_UI],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <a [routerLink]="['/nodes', node().name]" [class]="classes()">
      @if (compact()) {
        <strong class="font-mono text-small">{{ node().name }}</strong>
        <span class="text-meta" [class.text-danger]="hot()" [class.text-muted]="!hot()">{{ summary() }}</span>
        <corral-status-pill kind="member" [status]="node().status" />
      } @else {
        <div class="flex items-center justify-between gap-2">
          <strong class="font-mono text-small">{{ node().name }}</strong>
          <corral-status-pill kind="member" [status]="node().status" />
        </div>
        @if (node().live?.status === 'ok') {
          <div class="grid grid-cols-[3rem_1fr_3rem] items-center gap-x-2 gap-y-1.5 text-meta">
            @for (bar of bars(); track bar.label) {
              <span class="text-ink-soft">{{ bar.label }}</span>
              <div class="h-1.5 overflow-hidden rounded-full bg-sunken">
                <div class="h-full" [class]="bar.color" [style.width.%]="(bar.share ?? 0) * 100"></div>
              </div>
              <span class="text-right" [class.text-danger]="(bar.share ?? 0) >= 0.9" [class.text-warning]="(bar.share ?? 0) >= 0.75 && (bar.share ?? 0) < 0.9">{{ bar.text }}</span>
            }
          </div>
          <span class="text-meta text-muted">{{ t().dashboard.nodeCard.running(node().running, node().instances) }}</span>
        } @else {
          <span class="text-meta text-muted">
            {{ node().live?.reason || node().message || t().dashboard.nodeCard.noMetrics }}
          </span>
        }
      }
    </a>
  `,
})
export class NodeCardComponent {
  readonly node = input.required<NodeRow>();
  readonly compact = input(false);
  protected readonly t = t;

  protected readonly classes = computed(() => {
    const base = 'flex rounded-card border bg-surface p-3 text-ink no-underline hover:border-accent ';
    const layout = this.compact()
      ? 'flex-[1_1_14rem] items-center justify-between gap-2'
      : 'flex-col gap-2.5';
    return base + layout + ' ' + (BORDER[this.node().status] ?? 'border-line');
  });

  protected readonly bars = computed(() => {
    const color = (share: number | null) =>
      share != null && share >= 0.9 ? 'bg-danger' : share != null && share >= 0.75 ? 'bg-warning' : 'bg-accent';
    return [
      { label: 'CPU', share: this.node().cpuShare, text: this.pct(this.node().cpuShare), color: color(this.node().cpuShare) },
      { label: 'RAM', share: this.node().ramShare, text: this.pct(this.node().ramShare), color: color(this.node().ramShare) },
      { label: t().dashboard.nodeCard.disk, share: this.node().diskShare, text: this.pct(this.node().diskShare), color: color(this.node().diskShare) },
    ];
  });

  protected readonly hot = computed(() =>
    [this.node().ramShare, this.node().diskShare].some((s) => s != null && s >= 0.9),
  );

  protected readonly summary = computed(() => {
    const node = this.node();
    if (node.live?.status !== 'ok') {
      return node.status === 'offline' ? t().dashboard.nodeCard.offlineShort : t().dashboard.nodeCard.noMetricsShort;
    }
    if (node.diskShare != null && node.diskShare >= 0.9) {
      return t().dashboard.nodeCard.diskShare(this.pct(node.diskShare));
    }
    return `CPU ${this.pct(node.cpuShare)} · RAM ${this.pct(node.ramShare)}`;
  });

  private pct(share: number | null): string {
    return formatPercent(share === null ? null : share * 100);
  }
}
