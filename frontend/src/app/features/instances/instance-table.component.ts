import { ChangeDetectionStrategy, Component, computed, input, model, output, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { RouterLink } from '@angular/router';

import { InstanceRow } from '../../core/cluster.store';
import { t } from '../../core/i18n';
import { UNKNOWN, formatBitrate, formatBytes, formatPercent, formatUsedOf } from '../../shared/format';
import { CORRAL_UI, Pages, present } from '../../shared/ui';

type SortKey = 'name' | 'status' | 'member' | 'cpu' | 'memory' | 'network' | 'project';
interface Filter {
  readonly field: 'status' | 'member' | 'project' | 'managed';
  readonly value: string;
}


/**
 * DataTable · instancias (docs/design.md): search, filter chips, sortable columns, figures
 * right-aligned and tabular, the selected row lit (blue-50 and a 3 px bar, aria-selected), and
 * 10 rows a page. A row the monitor cannot speak for shows a dash, never a 0. With `removable`,
 * unmanaged rows can be checked and every row but a temporary copy's has a delete button; what deleting means (the
 * instance, or a plan to delete its stack) is the page's to say.
 */
@Component({
  selector: 'corral-instance-table',
  imports: [FormsModule, RouterLink, ...CORRAL_UI],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="flex flex-wrap items-center gap-2 px-4 py-3">
      <label for="instance-search" class="sr-only">{{ t().instances.table.search }}</label>
      <input corralControl id="instance-search" [placeholder]="t().instances.table.searchPlaceholder" class="max-w-xs flex-[1_1_12rem]"
             [ngModel]="query()" (ngModelChange)="query.set($event); pages.go(0)" />
      <label for="instance-filter" class="sr-only">{{ t().instances.table.addFilter }}</label>
      <select corralControl id="instance-filter" class="max-w-48" [ngModel]="''" (ngModelChange)="addFilter($event)">
        <option value="">{{ t().instances.table.filterPlaceholder }}</option>
        @for (option of filterOptions(); track option.field + option.value) {
          <option [value]="option.field + '|' + option.value">{{ filterLabel(option) }}</option>
        }
      </select>
      @for (filter of filters(); track filter.field + filter.value) {
        <span class="inline-flex h-7 items-center gap-1.5 rounded-full border border-accent-border bg-accent-soft pr-1 pl-3 text-small text-accent-strong">
          {{ filterLabel(filter) }}
          <button type="button" class="grid size-5 place-items-center rounded-full hover:bg-accent-border"
                  [attr.aria-label]="t().instances.table.removeFilter(filterLabel(filter))" (click)="removeFilter(filter)">
            <svg viewBox="0 0 10 10" class="size-2.5" aria-hidden="true"><path d="M2 2l6 6M8 2l-6 6" class="stroke-current" stroke-width="1.6" stroke-linecap="round" /></svg>
          </button>
        </span>
      }
      @if (filters().length) {
        <button type="button" class="text-small text-accent hover:underline" (click)="filters.set([])">{{ t().instances.table.clearAll }}</button>
      }
    </div>
    <div class="overflow-x-auto">
      <table corralTable>
        <thead>
          <tr corralTr>
            @if (removable()) {
              <th corralTh class="w-10">
                <input type="checkbox" [attr.aria-label]="t().instances.table.selectPage"
                       [checked]="pageChecked()" [disabled]="!pageUnmanaged().length" (change)="checkPage($any($event.target).checked)" />
              </th>
            }
            @for (column of columns(); track column.key) {
              <th corralTh [attr.aria-sort]="sort() === column.key ? (descending() ? 'descending' : 'ascending') : null"
                  [class.text-right]="column.numeric">
                <button type="button" class="inline-flex items-center gap-1 hover:text-ink" (click)="sortBy(column.key)">
                  {{ column.label }}
                  @if (sort() === column.key) { <span aria-hidden="true">{{ descending() ? '▼' : '▲' }}</span> }
                </button>
              </th>
            }
            <th corralTh>{{ t().common.type }}</th>
            <th corralTh>IP</th>
            @if (removable()) { <th corralTh><span class="sr-only">{{ t().instances.table.actions }}</span></th> }
          </tr>
        </thead>
        <tbody>
          @for (row of visible(); track row.key) {
            <tr corralTr [attr.aria-selected]="selectable() ? selected() === row.key : null"
                [attr.data-opens]="selectable() ? '' : null"
                [class.cursor-pointer]="selectable()" (click)="selectable() && selected.set(row.key)">
              @if (removable()) {
                <td corralTd>
                  @if (!row.inventory.managed && removable() === 'all') {
                    <input type="checkbox" [attr.aria-label]="t().instances.table.select(row.inventory.name)"
                           [checked]="checked().includes(row.key)" (click)="$event.stopPropagation()"
                           (change)="check(row.key, $any($event.target).checked)" />
                  }
                </td>
              }
              <td corralTd>
                <a [routerLink]="['/instances', row.inventory.project, row.inventory.name]"
                   class="font-mono font-medium text-ink hover:text-accent hover:underline" (click)="$event.stopPropagation()">
                  {{ row.inventory.name }}
                </a>
                @if (row.inventory.copy_of; as original) {
                  <span class="ml-2 text-meta text-muted">{{ t().common.copyOf }} <a [routerLink]="['/stacks', original.name]" class="font-mono text-accent hover:underline" (click)="$event.stopPropagation()">{{ original.name }}</a></span>
                } @else if (row.inventory.managed) {
                  <span class="ml-2 rounded-control bg-accent-soft px-1.5 py-0.5 text-meta text-accent-strong">{{ t().common.stack }}</span>
                }
              </td>
              <td corralTd><corral-status-pill kind="instance" [status]="row.inventory.status" /></td>
              <td corralTd class="font-mono">{{ row.inventory.member }}</td>
              <td corralTd class="text-right" [class.text-muted]="row.cpuPercent === null">{{ percent(row.cpuPercent) }}</td>
              <td corralTd class="text-right">{{ memory(row) }}</td>
              <td corralTd class="whitespace-nowrap text-right" [class.text-muted]="traffic(row) === null">
                @if (traffic(row) === null) { {{ dash }} } @else { ↓ {{ bitrate(row.live?.rx) }} · ↑ {{ bitrate(row.live?.tx) }} }
              </td>
              <td corralTd>{{ row.inventory.project }}</td>
              <td corralTd>{{ row.inventory.type === 'virtual-machine' ? t().common.vm : t().common.container }}</td>
              <td corralTd class="font-mono" [class.text-muted]="!row.addresses.length">
                {{ row.addresses.at(0) ?? dash }}
                @if (row.addresses.length > 1) { <span class="font-sans text-muted">+{{ row.addresses.length - 1 }}</span> }
              </td>
              @if (removable()) {
                <td corralTd class="text-right">
                  @if (!row.inventory.copy_of && (row.inventory.managed || removable() === 'all')) {
                    <button corralButton="ghost" size="icon" type="button"
                            [corralTooltip]="row.inventory.managed ? t().instances.table.deleteWithStack(row.inventory.name) : t().instances.table.delete(row.inventory.name)" (click)="$event.stopPropagation(); remove.emit(row)">
                      <corral-icon name="trash" />
                    </button>
                  }
                </td>
              }
            </tr>
          } @empty {
            <tr corralTr><td corralTd [attr.colspan]="removable() ? 11 : 9" class="py-8 text-center text-muted">{{ t().instances.table.noMatch }}</td></tr>
          }
        </tbody>
      </table>
    </div>
    <div class="flex min-h-12 flex-wrap items-center justify-between gap-3 border-t border-line-soft pl-4 text-small text-muted">
      <span>{{ t().instances.table.count(pages.total()) }}</span>
      <corral-pager [pages]="pages" [label]="t().instances.table.pages" />
    </div>
  `,
})
export class InstanceTableComponent {
  readonly rows = input.required<InstanceRow[]>();
  readonly selectable = input(false);
  readonly selected = model<string | null>(null);
  /** Which rows can be deleted: `all`, or `managed` only (through their stack's plan). */
  readonly removable = input<'all' | 'managed' | null>(null);
  /** The checked rows' keys: unmanaged instances only. */
  readonly checked = model<string[]>([]);
  readonly remove = output<InstanceRow>();

  protected readonly dash = UNKNOWN;
  protected readonly t = t;
  protected readonly query = signal('');
  protected readonly filters = signal<Filter[]>([]);
  protected readonly sort = signal<SortKey>('name');
  protected readonly descending = signal(false);
  protected readonly columns = computed<{ key: SortKey; label: string; numeric?: boolean }[]>(() => [
    { key: 'name', label: t().common.name },
    { key: 'status', label: t().common.status },
    { key: 'member', label: t().common.node },
    { key: 'cpu', label: 'CPU', numeric: true },
    { key: 'memory', label: t().instances.table.memory, numeric: true },
    { key: 'network', label: t().instances.table.network, numeric: true },
    { key: 'project', label: t().common.project },
  ]);

  protected readonly filterOptions = computed(() => {
    const rows = this.rows();
    const unique = (values: string[]) => [...new Set(values)].sort();
    const taken = new Set(this.filters().map((f) => f.field + f.value));
    return [
      ...unique(rows.map((r) => r.inventory.status)).map((v) => ({ field: 'status' as const, value: v })),
      ...unique(rows.map((r) => r.inventory.member)).map((v) => ({ field: 'member' as const, value: v })),
      ...unique(rows.map((r) => r.inventory.project)).map((v) => ({ field: 'project' as const, value: v })),
      { field: 'managed' as const, value: 'no' },
      { field: 'managed' as const, value: 'yes' },
    ].filter((option) => !taken.has(option.field + option.value));
  });

  private readonly filtered = computed(() => {
    const text = this.query().trim().toLowerCase();
    const filters = this.filters();
    const key = this.sort();
    const value = (row: InstanceRow): string | number =>
      ({
        name: row.inventory.name,
        status: row.inventory.status,
        member: row.inventory.member,
        project: row.inventory.project,
        cpu: row.cpuPercent ?? -1,
        memory: row.memoryUsed ?? -1,
        network: this.traffic(row) ?? -1,
      })[key];
    const rows = this.rows().filter((row) => {
      if (text && !row.key.toLowerCase().includes(text) && !row.addresses.some((a) => a.includes(text))) {
        return false;
      }
      return filters.every((f) =>
        f.field === 'managed'
          ? row.inventory.managed === (f.value === 'yes')
          : row.inventory[f.field] === f.value,
      );
    });
    const direction = this.descending() ? -1 : 1;
    return rows.sort((a, b) => (value(a) < value(b) ? -direction : value(a) > value(b) ? direction : 0));
  });

  protected readonly pages = new Pages(this.filtered);
  protected readonly visible = this.pages.items;

  protected readonly pageUnmanaged = computed(() =>
    this.removable() === 'all' ? this.visible().filter((r) => !r.inventory.managed).map((r) => r.key) : [],
  );
  protected readonly pageChecked = computed(() => {
    const keys = this.pageUnmanaged();
    return keys.length > 0 && keys.every((k) => this.checked().includes(k));
  });

  protected check(key: string, on: boolean): void {
    this.checked.update((keys) => (on ? [...new Set([...keys, key])] : keys.filter((k) => k !== key)));
  }

  protected checkPage(on: boolean): void {
    const page = this.pageUnmanaged();
    this.checked.update((keys) => (on ? [...new Set([...keys, ...page])] : keys.filter((k) => !page.includes(k))));
  }

  protected sortBy(key: SortKey): void {
    if (this.sort() === key) {
      this.descending.update((d) => !d);
    } else {
      this.sort.set(key);
      this.descending.set(key === 'cpu' || key === 'memory' || key === 'network');
    }
  }

  protected addFilter(encoded: string): void {
    if (!encoded) {
      return;
    }
    const [field, value] = encoded.split('|');
    const option = this.filterOptions().find((o) => o.field === field && o.value === value);
    if (option) {
      this.filters.update((list) => [...list, option]);
      this.pages.go(0);
    }
  }

  protected filterLabel(filter: Filter): string {
    const m = t().instances.table;
    switch (filter.field) {
      case 'status':
        return m.filterStatus(present('instance', filter.value).label);
      case 'member':
        return m.filterNode(filter.value);
      case 'project':
        return m.filterProject(filter.value);
      case 'managed':
        return filter.value === 'yes' ? m.filterManaged : m.filterUnmanaged;
    }
  }

  protected removeFilter(filter: Filter): void {
    this.filters.update((list) => list.filter((f) => f !== filter));
  }

  protected percent(value: number | null): string {
    return formatPercent(value);
  }

  /** Received plus sent, for sorting by who moves the most bytes; null when either is unknown. */
  protected traffic(row: InstanceRow): number | null {
    const rx = row.live?.rx;
    const tx = row.live?.tx;
    return rx != null && tx != null ? rx + tx : null;
  }

  protected bitrate(value: number | null | undefined): string {
    return formatBitrate(value);
  }

  protected memory(row: InstanceRow): string {
    if (row.memoryUsed === null) {
      return row.memoryLimit !== null && row.inventory.status !== 'Running'
        ? `0 / ${formatBytes(row.memoryLimit)}`
        : UNKNOWN;
    }
    if (row.unlimitedMemory) {
      return `${formatBytes(row.memoryUsed)} · ${t().instances.table.unlimited}`;
    }
    const used = formatUsedOf(row.memoryUsed, row.memoryLimit);
    return `${used.value} / ${used.of.replace(t().format.of(''), '')}`;
  }
}
