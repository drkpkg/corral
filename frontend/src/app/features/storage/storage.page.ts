import { ChangeDetectionStrategy, Component, DestroyRef, computed, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { RouterLink } from '@angular/router';

import { apiErrorMessage } from '../../core/api-error';
import { Cluster, PoolView, PoolsView } from '../../core/api-types';
import { ApiService } from '../../core/api.service';
import { AuthService } from '../../core/auth.service';
import { ClusterStore } from '../../core/cluster.store';
import { t } from '../../core/i18n';
import { UNKNOWN, formatBytes } from '../../shared/format';
import { CORRAL_UI, Pages, ToastService } from '../../shared/ui';

const GiB = 2 ** 30;

/**
 * Pools, booked against real capacity (ADR 0008), and every custom volume. A
 * loop-backed pool grows from here and never shrinks (ADR 0010).
 */
@Component({
  selector: 'corral-storage',
  imports: [FormsModule, RouterLink, ...CORRAL_UI],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <corral-page-header [heading]="t().storage.title"
                        [tip]="t().storage.tip">
      <button corralButton type="button" (click)="load()" [busy]="loading()">{{ loading() ? t().common.refreshing : t().common.refresh }}</button>
    </corral-page-header>
    @if (error()) {
      <corral-alert tone="danger">{{ error() }}</corral-alert>
    }

    <section class="overflow-hidden rounded-panel border border-line bg-surface" [attr.aria-label]="t().storage.pools">
      <h2 class="border-b border-line-soft px-5 py-3.5 text-section">{{ t().storage.pools }}</h2>
      @if (pools(); as view) {
        @if (view.status === 'unknown') {
          <p class="px-5 py-4 text-small text-unknown">{{ t().common.noDataReason(view.reason ?? '') }}</p>
        }
        <ul class="divide-y divide-line-soft">
          @for (pool of poolPages.items(); track pool.pool + (pool.member ?? '')) {
            <li class="flex flex-col gap-3 px-5 py-4">
              <div class="flex flex-wrap items-center gap-2">
                <code class="text-body font-medium text-ink">{{ pool.pool }}</code>
                <span class="text-meta text-muted">{{ pool.driver }} · {{ kind(pool) }}@if (pool.member) { · {{ pool.member }} }</span>
                @if (pool.pool === cluster()?.stack_pool) { <corral-badge tone="accent">{{ t().storage.stacks }}</corral-badge> }
                @if (pool.quota_enforced === false) { <corral-badge tone="warning">{{ t().storage.quotaNotEnforced }}</corral-badge> }
                <span class="ml-auto text-small text-ink-soft">{{ t().storage.free }} <strong class="text-ink">{{ bytes(pool.free) }}</strong></span>
              </div>
              @if (pool.status === 'unknown') {
                <corral-usage-bar [label]="t().storage.usage" [detail]="t().common.noDataReason(pool.reason ?? '')" />
              } @else {
                <corral-usage-bar [label]="t().storage.used" [share]="share(pool.used, pool.total)"
                                  [detail]="bytes(pool.used) + ' ' + t().format.of(bytes(pool.total))" />
                <corral-usage-bar [label]="t().storage.booked" [share]="share(pool.booked, pool.total)"
                                  [detail]="pool.booked == null ? t().common.noDataReason(unknownNames(pool)) : bytes(pool.booked) + ' ' + t().format.of(bytes(pool.total))" />
                @if (pool.booked_unmanaged) {
                  <p class="text-meta text-muted">{{ t().storage.bookedUnmanaged(bytes(pool.booked_unmanaged)) }}</p>
                }
              }
              @if (pool.growable && pool.member && auth.can('admin')) {
                @if (growing() === key(pool)) {
                  <!-- The buttons drop by the label's height to line up with the input. -->
                  <form ngNativeValidate class="flex flex-wrap items-start gap-2" (ngSubmit)="grow(pool)">
                    <corral-field [label]="t().storage.newSize" [controlId]="'grow-' + key(pool)"
                                  [hint]="t().storage.growHint(bytes(pool.size))">
                      <input corralControl type="number" [id]="'grow-' + key(pool)" name="size" class="w-32"
                             [min]="sizeGiB(pool) + 1" [(ngModel)]="newSize" required />
                    </corral-field>
                    <div class="flex gap-2 pt-6.5">
                      <button corralButton="primary" type="submit" [busy]="busy()" [disabled]="busy() || !newSize || newSize <= sizeGiB(pool)">
                        {{ busy() ? t().storage.growing : t().storage.grow }}
                      </button>
                      <button corralButton="ghost" type="button" (click)="growing.set('')">{{ t().common.cancel }}</button>
                    </div>
                  </form>
                } @else {
                  <div><button corralButton size="sm" type="button" (click)="startGrow(pool)">{{ t().storage.resize }}</button></div>
                }
              }
            </li>
          }
        </ul>
        <corral-pager [pages]="poolPages" [label]="t().storage.poolPages" />
      } @else {
        <div class="flex flex-col gap-2 px-5 py-4" aria-busy="true">
          <div class="corral-skeleton h-4 w-1/3 rounded-control bg-sunken"></div>
          <div class="corral-skeleton h-1.5 rounded-full bg-sunken"></div>
        </div>
      }
    </section>

    <section class="overflow-hidden rounded-panel border border-line bg-surface" [attr.aria-label]="t().storage.volumes">
      <h2 class="border-b border-line-soft px-5 py-3.5 text-section">{{ t().storage.volumes }}</h2>
      <div class="overflow-x-auto">
        <table corralTable>
          <thead>
            <tr corralTr>
              <th corralTh>{{ t().common.name }}</th><th corralTh>{{ t().storage.pool }}</th><th corralTh>{{ t().common.project }}</th><th corralTh>{{ t().common.node }}</th>
              <th corralTh class="text-right">{{ t().common.size }}</th><th corralTh>{{ t().storage.usedBy }}</th><th corralTh>{{ t().storage.management }}</th>
            </tr>
          </thead>
          <tbody>
            @for (volume of volumePages.items(); track volume.project + volume.pool + volume.name) {
              <tr corralTr>
                <td corralTd class="font-mono font-medium">{{ volume.name }}</td>
                <td corralTd class="font-mono">{{ volume.pool }}</td>
                <td corralTd>{{ volume.project }}</td>
                <td corralTd class="font-mono">{{ volume.member || dash }}</td>
                <td corralTd class="text-right">{{ volume.size ?? t().storage.noQuota }}</td>
                <td corralTd>
                  @for (user of usedBy(volume.used_by); track user) {
                    <a [routerLink]="['/instances', volume.project, user]" class="mr-2 font-mono text-accent hover:underline">{{ user }}</a>
                  } @empty { <span class="text-muted">{{ dash }}</span> }
                </td>
                <td corralTd>
                  @if (volume.copy_of; as original) {
                    <span class="text-meta text-muted">{{ t().common.copyOf }} <a [routerLink]="['/stacks', original.name]" class="font-mono text-accent hover:underline">{{ original.name }}</a></span>
                  } @else {
                    <corral-badge [tone]="volume.managed ? 'accent' : 'neutral'">{{ volume.managed ? t().common.stack : t().storage.unmanaged }}</corral-badge>
                  }
                </td>
              </tr>
            } @empty {
              <tr corralTr><td corralTd colspan="7" class="py-8 text-center text-muted">{{ t().storage.noVolumes }}</td></tr>
            }
          </tbody>
        </table>
      </div>
      <corral-pager [pages]="volumePages" [label]="t().storage.volumePages" />
    </section>
  `,
})
export class StoragePage {
  private readonly api = inject(ApiService);
  private readonly toasts = inject(ToastService);
  protected readonly auth = inject(AuthService);
  protected readonly store = inject(ClusterStore);
  protected readonly dash = UNKNOWN;
  protected readonly t = t;

  protected readonly pools = signal<PoolsView | null>(null);
  protected readonly poolPages = new Pages(computed(() => this.pools()?.pools ?? []));
  protected readonly volumePages = new Pages(computed(() => this.store.inventory()?.volumes ?? []));
  protected readonly cluster = signal<Cluster | null>(null);
  protected readonly loading = signal(false);
  protected readonly busy = signal(false);
  protected readonly error = signal('');
  protected readonly growing = signal('');
  protected newSize = 0;

  constructor() {
    inject(DestroyRef).onDestroy(this.store.acquire());
    void this.load();
  }

  protected async load(): Promise<void> {
    this.loading.set(true);
    this.error.set('');
    try {
      const [pools, cluster] = await Promise.all([this.api.pools(), this.api.cluster()]);
      this.pools.set(pools);
      this.cluster.set(cluster);
    } catch (error) {
      this.error.set(apiErrorMessage(error, t().storage.readFailed));
    } finally {
      this.loading.set(false);
    }
  }

  protected key(pool: PoolView): string {
    return `${pool.pool}-${pool.member}`;
  }

  protected sizeGiB(pool: PoolView): number {
    return Math.floor((pool.size ?? 0) / GiB);
  }

  protected startGrow(pool: PoolView): void {
    this.newSize = this.sizeGiB(pool) + 10;
    this.growing.set(this.key(pool));
  }

  protected async grow(pool: PoolView): Promise<void> {
    this.busy.set(true);
    this.error.set('');
    try {
      await this.api.growPool(pool.pool, pool.member!, `${this.newSize}GiB`);
      this.growing.set('');
      this.toasts.show(t().storage.grown(pool.pool, this.newSize));
      await this.load();
    } catch (error) {
      this.error.set(apiErrorMessage(error, t().storage.growFailed));
    } finally {
      this.busy.set(false);
    }
  }

  protected kind(pool: PoolView): string {
    return t().storage.kinds[pool.kind ?? 'other'] ?? '';
  }

  protected share(used: number | null | undefined, total: number | null | undefined): number | null {
    return used != null && total ? used / total : null;
  }

  protected unknownNames(pool: PoolView): string {
    return (pool.unknown_volumes ?? []).map((v) => v.name).join(', ') || t().storage.noQuotaNorUsage;
  }

  protected usedBy(paths: string[]): string[] {
    return paths.map((p) => p.split('/').pop()?.split('?')[0] ?? p);
  }

  protected bytes(value: number | null | undefined): string {
    return formatBytes(value);
  }
}
