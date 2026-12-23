import { ChangeDetectionStrategy, Component, DestroyRef, computed, inject, signal } from '@angular/core';
import { RouterLink } from '@angular/router';

import { ClusterStore } from '../../core/cluster.store';
import { t } from '../../core/i18n';
import {
  UNKNOWN,
  formatBitrate,
  formatNumber,
  formatPercent,
  formatUsedOf,
  formatWhen,
} from '../../shared/format';
import { CORRAL_UI, Pages, SparklineComponent } from '../../shared/ui';
import { WarningRowComponent } from '../../shared/warnings.component';
import { InstanceTableComponent } from '../instances/instance-table.component';
import { NodeCardComponent } from '../nodes/node-card.component';
import { AttentionItem, attention } from './attention';

/**
 * The cluster's dashboard (docs/design.md, "06 · Dashboard del clúster"): what needs attention,
 * its capacity, its members, every instance, and the selected one's lines. Live from the monitor
 * (ADR 0016); the inventory refreshes every 15 s. A sample that is too old greys the cards.
 */
@Component({
  selector: 'corral-dashboard',
  imports: [RouterLink, InstanceTableComponent, NodeCardComponent, SparklineComponent, WarningRowComponent, ...CORRAL_UI],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <corral-page-header [heading]="t().dashboard.title(store.cluster()?.name ?? '')" [description]="subtitle()">
      <button corralButton type="button" (click)="store.refresh()">{{ t().common.refresh }}</button>
      <a corralButton="primary" routerLink="/stacks/new">{{ t().dashboard.createStack }}</a>
    </corral-page-header>

    @if (store.error()) {
      <corral-alert tone="danger" [heading]="t().dashboard.readFailed">
        <span>{{ store.error() }}</span>
        <button corralButton size="sm" type="button" class="ml-auto" (click)="store.refresh()">{{ t().common.retry }}</button>
      </corral-alert>
    }
    @if (attentionItems().length) {
      <corral-card [heading]="t().dashboard.attention.title" [padded]="false">
        <ul class="divide-y divide-line-soft">
          @for (item of attentionPages.items(); track item.id) {
            <li class="grid grid-cols-1 items-start justify-items-start gap-x-3 gap-y-1 px-5 py-2.5 sm:grid-cols-[8rem_minmax(0,1fr)_auto]"
                [class.opacity-60]="item.level === 'seen'">
              @switch (item.kind) {
                @case ('node') {
                  <corral-status-pill kind="member" [status]="item.status" />
                  <div class="flex min-w-0 flex-col">
                    <span class="text-small font-medium">{{ t().common.node }} <a [routerLink]="['/nodes', item.name]" class="font-mono text-accent hover:underline">{{ item.name }}</a></span>
                    <span class="text-meta text-muted break-words">{{ nodeReason(item) }}</span>
                  </div>
                }
                @case ('stack') {
                  <corral-status-pill kind="stack" [status]="item.status" />
                  <div class="flex min-w-0 flex-col">
                    <span class="text-small font-medium">{{ t().dashboard.attention.stack }} <a [routerLink]="['/stacks', item.name]" class="font-mono text-accent hover:underline">{{ item.name }}</a></span>
                    <span class="text-meta text-muted">{{ item.status === 'failed' ? t().dashboard.attention.stackFailed : t().dashboard.attention.stackUnknown }}</span>
                  </div>
                }
                @case ('backup') {
                  <corral-status-pill kind="schedule" [status]="item.status" />
                  <div class="flex min-w-0 flex-col">
                    <span class="text-small font-medium">{{ t().dashboard.attention.backup }} <a [routerLink]="['/stacks', item.name]" class="font-mono text-accent hover:underline">{{ item.name }}</a></span>
                    <span class="text-meta text-muted break-words">{{ item.detail }}</span>
                  </div>
                }
                @case ('warnings') {
                  <corral-status-pill status="unknown" />
                  <div class="flex min-w-0 flex-col">
                    <span class="text-small font-medium">{{ t().dashboard.warnings }}</span>
                    <span class="text-meta text-muted break-words">{{ item.detail || t().dashboard.attention.warningsUnread }}</span>
                  </div>
                }
                @default {
                  <corral-warning-row [warning]="item.warning!" (changed)="store.warnings.set($event)" />
                }
              }
            </li>
          }
        </ul>
        <corral-pager [pages]="attentionPages" [label]="t().dashboard.attention.pages" />
      </corral-card>
    }

    <section [attr.aria-label]="t().dashboard.capacity" class="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
      @let c = store.capacity();
      <corral-metric-card label="CPU" [state]="metricState(c.cpu)" [value]="used(c.cpu, c.threads).value"
                          [of]="c.threads != null ? t().dashboard.ofThreads(c.threads) : ''"
                          [share]="share(c.cpu, c.threads)" [note]="note()" />
      <corral-metric-card [label]="t().dashboard.memory" [state]="metricState(c.memoryUsed)"
                          [value]="bytesOf(c.memoryUsed, c.memoryTotal).value" [of]="bytesOf(c.memoryUsed, c.memoryTotal).of"
                          [share]="share(c.memoryUsed, c.memoryTotal)" [note]="note()" />
      <corral-metric-card [label]="t().dashboard.storage" [state]="metricState(c.storageUsed)"
                          [value]="bytesOf(c.storageUsed, c.storageTotal).value" [of]="bytesOf(c.storageUsed, c.storageTotal).of"
                          [share]="share(c.storageUsed, c.storageTotal)"
                          [note]="staleNote() || storageNote(share(c.storageUsed, c.storageTotal))" />
      <corral-metric-card [label]="t().dashboard.network" [state]="metricState(c.rx)"
                          [value]="'↓ ' + bitrate(c.rx)" [of]="'↑ ' + bitrate(c.tx)" [note]="staleNote()">
        <corral-net-chart [rx]="store.networkSeries('rx')" [tx]="store.networkSeries('tx')" [label]="t().dashboard.networkChart" />
      </corral-metric-card>
    </section>

    <section [attr.aria-label]="t().dashboard.nodes" class="flex flex-wrap gap-3">
      @for (node of store.nodes(); track node.name) {
        <corral-node-card [node]="node" [compact]="true" />
      }
    </section>

    <div class="flex flex-wrap items-start gap-5">
      <section [attr.aria-label]="t().dashboard.instances" class="min-w-0 flex-[999_1_32rem] overflow-hidden rounded-panel border border-line bg-surface">
        <corral-instance-table [rows]="store.instanceRows()" [selectable]="true" [(selected)]="selected" />
      </section>
      <aside [attr.aria-label]="t().dashboard.selectedInstance" class="flex min-w-0 flex-[1_1_18rem] flex-col gap-3 rounded-panel border border-line bg-surface p-4">
        @if (selectedRow(); as row) {
          <div class="flex items-center justify-between gap-2">
            <strong class="font-mono text-body">{{ row.inventory.name }}</strong>
            <a [routerLink]="['/instances', row.inventory.project, row.inventory.name]" class="text-small text-accent hover:underline">{{ t().dashboard.openDetail }}</a>
          </div>
          <div class="flex flex-col gap-1">
            <div class="flex justify-between text-small"><span>CPU</span><span>{{ percent(row.cpuPercent) }}</span></div>
            <corral-sparkline series="cpu" [values]="series(row.key, 'cpu')" [max]="row.live?.cpus ?? null"
                              [label]="t().common.last10Minutes(t().dashboard.cpuOf(row.inventory.name))" />
          </div>
          <div class="flex flex-col gap-1">
            <div class="flex justify-between text-small"><span>{{ t().dashboard.memory }}</span><span>{{ memory(row.memoryUsed, row.live?.memory_total ?? null) }}</span></div>
            <corral-sparkline series="memory" [values]="series(row.key, 'memory_used')" [max]="row.live?.memory_total ?? null"
                              [label]="t().common.last10Minutes(t().dashboard.memoryOf(row.inventory.name))" />
          </div>
          <div class="flex flex-col gap-1">
            <div class="flex justify-between text-small"><span>{{ t().dashboard.network }}</span><span>↓ {{ bitrate(row.live?.rx ?? null) }} · ↑ {{ bitrate(row.live?.tx ?? null) }}</span></div>
            <corral-sparkline series="net" [values]="series(row.key, 'rx')" [second]="series(row.key, 'tx')"
                              [label]="t().common.last10Minutes(t().dashboard.networkOf(row.inventory.name))" />
          </div>
          <p class="border-t border-line-soft pt-2.5 text-meta text-muted">
            {{ row.inventory.type === 'virtual-machine' ? t().common.vm : t().common.container }}
            @if (row.inventory.image) { · {{ row.inventory.image }} }
            · {{ row.inventory.member }}
          </p>
        } @else {
          <p class="text-small text-muted">{{ t().dashboard.selectInstance }}</p>
        }
      </aside>
    </div>
  `,
})
export class DashboardPage {
  protected readonly store = inject(ClusterStore);
  protected readonly selected = signal<string | null>(null);
  protected readonly t = t;

  protected readonly selectedRow = computed(
    () => this.store.instanceRows().find((r) => r.key === this.selected()) ?? null,
  );

  protected readonly attentionItems = computed(() =>
    attention(this.store.nodes(), this.store.stacks(), this.store.warnings()),
  );
  protected readonly attentionPages = new Pages(this.attentionItems);

  protected readonly subtitle = computed(() => {
    const nodes = this.store.nodes().length;
    const instances = this.store.instanceRows().length;
    const at = this.store.sampleAt() ?? this.store.loadedAt();
    return t().dashboard.subtitle(nodes, instances, formatWhen(at));
  });

  /** Under a greyed card: how old its figure is. */
  protected readonly staleNote = computed(() =>
    this.store.stale() ? t().common.lastReading(formatWhen(this.store.sampleAt())) : '',
  );
  protected readonly note = computed(() => this.staleNote() || this.partial());

  protected readonly partial = computed(() => {
    const c = this.store.capacity();
    return c.missing.length
      ? t().dashboard.partial(c.reporting, c.total, c.missing.join(', '))
      : '';
  });

  constructor() {
    inject(DestroyRef).onDestroy(this.store.acquire());
  }

  protected metricState(value: number | null) {
    if (!this.store.latest()) {
      return 'loading' as const;
    }
    if (value === null) {
      return 'nodata' as const;
    }
    if (this.store.stale()) {
      return 'stale' as const;
    }
    return this.store.capacity().missing.length ? ('partial' as const) : ('ok' as const);
  }

  protected nodeReason(item: AttentionItem): string {
    if (item.status === 'degraded') {
      return t().dashboard.degradedDetail;
    }
    return item.detail || (item.status === 'offline' ? t().dashboard.attention.nodeOffline : t().dashboard.attention.nodeUnread);
  }

  protected share(used: number | null, total: number | null): number | null {
    return used != null && total ? used / total : null;
  }

  protected used(used: number | null, total: number | null) {
    return { value: used == null ? UNKNOWN : formatNumber(used), of: total };
  }

  protected bytesOf(used: number | null, total: number | null) {
    return formatUsedOf(used, total);
  }

  protected bitrate(value: number | null): string {
    return formatBitrate(value);
  }

  protected percent(value: number | null): string {
    return formatPercent(value);
  }

  protected memory(used: number | null, total: number | null): string {
    const u = formatUsedOf(used, total);
    return u.of ? `${u.value} ${u.of}` : u.value;
  }

  protected storageNote(share: number | null): string {
    if (share != null && share >= 0.9) {
      return t().dashboard.storageCritical;
    }
    return share != null && share >= 0.75 ? t().dashboard.storageHigh : '';
  }

  protected series(key: string, field: 'cpu' | 'memory_used' | 'rx' | 'tx'): (number | null)[] {
    return this.store.monitor.instanceSeries(key, (i) => i[field]);
  }
}
