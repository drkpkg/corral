import { ChangeDetectionStrategy, Component, DestroyRef, computed, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Router, RouterLink } from '@angular/router';

import { apiErrorMessage } from '../../core/api-error';
import { ApiService } from '../../core/api.service';
import { AuthService } from '../../core/auth.service';
import { ClusterStore, InstanceRow } from '../../core/cluster.store';
import { t } from '../../core/i18n';
import { formatWhen } from '../../shared/format';
import { CORRAL_UI, ToastService } from '../../shared/ui';
import { InstanceTableComponent } from './instance-table.component';

interface Removal {
  readonly row: InstanceRow;
  readonly outcome: '' | 'running' | 'succeeded' | 'failed';
  readonly message: string;
}

/**
 * Every instance in every project, of a stack or not (ADR 0012, ADR 0015). An admin deletes
 * unmanaged ones from here, one or several; a stack's instance is deleted with its stack, through
 * the stack's delete plan, since its existence is the manifest's (ADR 0009). The delete dialog is
 * busy while it works: it stays open and shows each instance's outcome.
 */
@Component({
  selector: 'corral-instance-list',
  imports: [FormsModule, RouterLink, InstanceTableComponent, ...CORRAL_UI],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <corral-page-header [heading]="t().instances.list.title" [description]="subtitle()">
      <button corralButton type="button" (click)="store.refresh()">{{ t().common.refresh }}</button>
      @if (auth.can('operator')) {
        <a corralButton="primary" routerLink="/instances/new">{{ t().instances.list.new }}</a>
      }
    </corral-page-header>
    @if (store.inventory()?.status === 'unknown') {
      <corral-alert tone="danger" [heading]="t().instances.list.inventoryUnknown">{{ store.inventory()!.reason }}</corral-alert>
    }
    @if (store.error()) {
      <corral-alert tone="danger" [heading]="t().instances.list.readFailed">
        <span>{{ store.error() }}</span>
        <button corralButton size="sm" type="button" class="ml-auto" (click)="store.refresh()">{{ t().common.retry }}</button>
      </corral-alert>
    }
    @if (checked().length) {
      <div class="flex flex-wrap items-center gap-3 rounded-card border border-line bg-surface px-4 py-2 text-small">
        <span>{{ t().instances.list.selected(checked().length) }}</span>
        <button corralButton="danger" size="sm" type="button" (click)="confirmRemoval(checkedRows())">{{ t().common.deleteEllipsis }}</button>
        <button corralButton="ghost" size="sm" type="button" (click)="checked.set([])">{{ t().instances.list.clearSelection }}</button>
      </div>
    }
    <section class="overflow-hidden rounded-panel border border-line bg-surface">
      <corral-instance-table [rows]="store.instanceRows()" [removable]="removable()" [(checked)]="checked" (remove)="removeRow($event)" />
    </section>

    <corral-dialog [heading]="removalHeading()" [open]="removals().length > 0" [busy]="removing()" (closed)="closeRemoval()">
      <div class="flex flex-col gap-1 text-small">
        <span>{{ t().instances.remove.intro }}</span>
        @for (r of removals(); track r.row.key) {
          <span class="flex items-center gap-2">
            <span class="font-mono">{{ r.row.inventory.project }}/{{ r.row.inventory.name }}</span>
            <span class="text-meta text-muted">{{ r.row.inventory.type === 'virtual-machine' ? t().common.vm : t().common.containerLower }} · {{ r.row.inventory.member }}{{ r.row.inventory.status === 'Running' ? t().instances.remove.stopsFirst : '' }}</span>
            @switch (r.outcome) {
              @case ('running') { <corral-badge tone="info">{{ t().instances.remove.running }}</corral-badge> }
              @case ('succeeded') { <corral-badge tone="success">{{ t().instances.remove.succeeded }}</corral-badge> }
              @case ('failed') { <corral-badge tone="danger">{{ t().instances.remove.failed }}</corral-badge> }
            }
          </span>
          @if (r.message) { <span class="pl-4 text-meta text-danger">{{ r.message }}</span> }
        }
        <span class="text-muted">{{ t().instances.remove.volumesKept }}</span>
      </div>
      <form ngNativeValidate class="flex flex-col gap-4" (ngSubmit)="remove()">
        <corral-field [label]="t().common.typeToConfirm(confirmation())" controlId="confirm-removal">
          <input corralControl id="confirm-removal" name="confirm" class="font-mono" autocomplete="off" [(ngModel)]="typed" [disabled]="removing()" />
        </corral-field>
        <div class="flex justify-end gap-2">
          <button corralButton type="button" [disabled]="removing()" (click)="closeRemoval()">{{ finished() ? t().common.close : t().common.cancel }}</button>
          <button corralButton="danger" type="submit" [busy]="removing()" [disabled]="typed !== confirmation() || removing()">
            {{ removing() ? t().common.deleting : finished() ? t().instances.remove.retryFailed : removals().length === 1 ? t().instances.remove.deleteOne : t().instances.remove.deleteMany(removals().length) }}
          </button>
        </div>
      </form>
    </corral-dialog>

    <corral-dialog [heading]="t().instances.stackDelete.heading(stackRow()?.inventory?.name ?? '')" [open]="!!stackRow()" [busy]="planning()" (closed)="stackRow.set(null)">
      @if (stackRow(); as row) {
        <div class="flex flex-col gap-2 text-small">
          <span>
            {{ t().instances.stackDelete.belongs }} <strong class="font-mono">{{ stackName(row) ?? row.inventory.stack }}</strong>{{ t().instances.stackDelete.recreates }}
          </span>
          <span class="text-muted">{{ t().instances.stackDelete.stackInstances }} <span class="font-mono">{{ stackInstances(row).join(', ') }}</span></span>
        </div>
        @if (planError()) {
          <corral-alert tone="danger">{{ planError() }}</corral-alert>
        }
        <div class="flex justify-end gap-2">
          <button corralButton type="button" [disabled]="planning()" (click)="stackRow.set(null)">{{ t().common.cancel }}</button>
          <button corralButton="danger" type="button" [busy]="planning()" [disabled]="planning() || !stackName(row)" (click)="planStackDelete(row)">
            {{ t().instances.stackDelete.plan }}
          </button>
        </div>
      }
    </corral-dialog>
  `,
})
export class InstanceListPage {
  protected readonly store = inject(ClusterStore);
  protected readonly auth = inject(AuthService);
  private readonly api = inject(ApiService);
  private readonly router = inject(Router);
  private readonly toasts = inject(ToastService);

  protected readonly checked = signal<string[]>([]);
  protected readonly removals = signal<Removal[]>([]);
  protected readonly removing = signal(false);
  protected readonly stackRow = signal<InstanceRow | null>(null);
  protected readonly planning = signal(false);
  protected readonly planError = signal('');
  protected typed = '';
  protected readonly t = t;

  protected readonly subtitle = computed(() => {
    const rows = this.store.instanceRows();
    const unmanaged = rows.filter((r) => !r.inventory.managed).length;
    return t().instances.list.subtitle(rows.length, unmanaged, formatWhen(this.store.loadedAt()));
  });
  protected readonly removable = computed(() => (this.auth.can('admin') ? 'all' : this.auth.can('operator') ? 'managed' : null));
  protected readonly checkedRows = computed(() => {
    const keys = new Set(this.checked());
    return this.store.instanceRows().filter((r) => keys.has(r.key) && !r.inventory.managed);
  });
  protected readonly removalHeading = computed(() => {
    const list = this.removals();
    return list.length === 1 ? t().instances.remove.headingOne(list[0].row.inventory.name) : t().instances.remove.headingMany(list.length);
  });
  /** One instance: its name. Several: `eliminar N`, so a long list is not confirmed by habit. */
  protected readonly confirmation = computed(() => {
    const list = this.removals();
    return list.length === 1 ? list[0].row.inventory.name : t().instances.remove.confirmMany(list.length);
  });
  protected readonly finished = computed(() => this.removals().some((r) => r.outcome === 'failed') && !this.removing());

  constructor() {
    inject(DestroyRef).onDestroy(this.store.acquire());
  }

  protected removeRow(row: InstanceRow): void {
    if (row.inventory.managed) {
      this.planError.set('');
      this.stackRow.set(row);
    } else {
      this.confirmRemoval([row]);
    }
  }

  protected confirmRemoval(rows: InstanceRow[]): void {
    this.typed = '';
    this.removals.set(rows.map((row) => ({ row, outcome: '', message: '' })));
  }

  protected closeRemoval(): void {
    if (!this.removing()) {
      this.removals.set([]);
    }
  }

  /** One after the other: each delete stops the instance first and waits for Incus. */
  protected async remove(): Promise<void> {
    this.removing.set(true);
    const pending = this.removals().filter((r) => r.outcome !== 'succeeded');
    for (const { row } of pending) {
      const { project, name } = row.inventory;
      this.update(row.key, 'running', '');
      try {
        const result = await this.api.instanceDelete(project, name, name);
        const ok = result.outcome === 'succeeded';
        this.update(row.key, ok ? 'succeeded' : 'failed', ok ? '' : result.message);
      } catch (error) {
        this.update(row.key, 'failed', apiErrorMessage(error, t().instances.remove.deleteFailed));
      }
    }
    const done = this.removals().filter((r) => r.outcome === 'succeeded').map((r) => r.row.key);
    this.checked.update((keys) => keys.filter((k) => !done.includes(k)));
    // Busy through the read, so the dialog cannot send a retry before the list is current.
    await this.store.refresh();
    this.removing.set(false);
    if (done.length) {
      this.toasts.show(done.length === 1 ? t().instances.remove.deletedOne(done[0].split('/')[1]) : t().instances.remove.deletedMany(done.length), 'success');
    }
    if (!this.removals().some((r) => r.outcome === 'failed')) {
      this.removals.set([]);
    }
  }

  protected stackName(row: InstanceRow): string | null {
    return this.store.stacks().find((s) => s.id === row.inventory.stack)?.name ?? null;
  }

  protected stackInstances(row: InstanceRow): string[] {
    return this.store
      .instanceRows()
      .filter((r) => r.inventory.stack === row.inventory.stack)
      .map((r) => r.inventory.name);
  }

  protected async planStackDelete(row: InstanceRow): Promise<void> {
    const stack = this.stackName(row);
    if (!stack) {
      return;
    }
    this.planning.set(true);
    this.planError.set('');
    try {
      const plan = await this.api.plan(stack, 'delete');
      this.stackRow.set(null);
      await this.router.navigate(['/plans', plan.id]);
    } catch (error) {
      this.planError.set(apiErrorMessage(error, t().instances.stackDelete.planFailed));
    } finally {
      this.planning.set(false);
    }
  }

  private update(key: string, outcome: Removal['outcome'], message: string): void {
    this.removals.update((list) => list.map((r) => (r.row.key === key ? { ...r, outcome, message } : r)));
  }
}
