import { ChangeDetectionStrategy, Component, computed, effect, inject, input, signal, untracked } from '@angular/core';
import { FormsModule } from '@angular/forms';

import { ConfigKey, InstanceDetail } from '../../core/api-types';
import { ApiService } from '../../core/api.service';
import { t } from '../../core/i18n';
import { CORRAL_UI, Pages } from '../../shared/ui';
import { DeviceRow, deviceRows, devicesOf } from './advanced';
import { describeKeys } from './config-keys';
import { DeviceRowsComponent } from './device-rows.component';
import { InstanceActions } from './instance-actions';

const LOCKED = /^(image\.|volatile\.|user\.corral\.)/;
// The root disk and the NIC are the cluster's stack pool and network (ADR 0014, ADR 0017).
const FIXED_DEVICES = ['root', 'eth0'];

interface ConfigRow {
  key: string;
  value: string;
  original: string | null;
}

/**
 * The instance's Recursos tab: its config keys and its devices, each with its own editor, its
 * own error and its own save (ADR 0015). The rows follow the server while they are only shown.
 * In edit mode they are the user's: a poll, another action and a refused save leave them, and
 * leaving edit mode (a save that worked, or Discard) reads them again.
 */
@Component({
  selector: 'corral-instance-resources',
  imports: [FormsModule, DeviceRowsComponent, ...CORRAL_UI],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'flex flex-col gap-5' },
  template: `
    @let d = detail();
    <section class="flex flex-col gap-3 rounded-panel border border-line bg-surface p-5">
      <div class="flex flex-wrap items-center justify-between gap-2">
        <h2 class="text-section">{{ t().instance.resources.config }}</h2>
        @if (editable() && !editing()) {
          <button corralButton size="sm" type="button" (click)="startEditing()">{{ t().common.edit }}</button>
        }
      </div>
      @if (d.copy_of) {
        <corral-alert tone="info">{{ t().instance.resources.ofCopy }}</corral-alert>
      } @else if (d.managed) {
        <corral-alert tone="info">{{ t().instance.resources.managedBy(d.stack?.name ?? '') }}</corral-alert>
      }
      <div>
        @for (row of editing() ? rows() : configPages.items(); track $index) {
          <div class="grid grid-cols-1 gap-1 border-t border-line-soft py-2 text-small first:border-t-0 sm:grid-cols-[14rem_1fr_auto] sm:items-center sm:gap-3">
            <div class="flex min-w-0 flex-col">
              @if (editing() && row.original === null) {
                <input corralControl class="font-mono" list="config-keys" [attr.aria-label]="t().instance.resources.newKey($index + 1)" [(ngModel)]="row.key" placeholder="limits.cpu" />
              } @else {
                <span class="font-mono text-ink-soft">{{ row.key }}</span>
              }
              @if (editing() && row.key.trim()) {
                @let about = describeKey(row.key.trim());
                @if (about) {
                  <span class="text-meta text-muted">{{ about.description }}{{ about.live ? '' : ' · ' + t().instance.resources.onRestart }}</span>
                } @else if (configKeys().length && !locked(row.key)) {
                  <span class="text-meta text-warning">{{ t().common.keyNotDocumented }}</span>
                }
              }
            </div>
            @if (editing() && !locked(row.key)) {
              <div class="flex flex-wrap items-center gap-2">
                <input corralControl class="max-w-md font-mono" [attr.aria-label]="t().instance.resources.valueOf(row.key)" [(ngModel)]="row.value" />
                @if (row.original !== null && row.value !== row.original) {
                  <span class="text-meta text-warning">{{ t().instance.resources.pendingBefore(row.original) }}</span>
                }
                @if (describeKey(row.key.trim())?.type === 'bool' && row.value !== 'true' && row.value !== 'false') {
                  <span class="text-meta text-danger">{{ t().instance.resources.trueOrFalse }}</span>
                }
              </div>
            } @else {
              <span class="flex items-center gap-2">
                <span class="font-mono break-all">{{ row.value }}</span>
                @if (locked(row.key)) { <span class="font-mono text-meta text-muted">{{ t().instance.resources.readOnly }}</span> }
              </span>
            }
            @if (editing() && !locked(row.key)) {
              <button corralButton="ghost" size="sm" type="button" (click)="removeRow($index)">{{ t().common.remove }}</button>
            }
          </div>
        }
        @for (key of d.environment_keys; track key) {
          <div class="grid grid-cols-1 gap-1 border-t border-line-soft py-2 text-small sm:grid-cols-[14rem_1fr]">
            <span class="font-mono text-ink-soft">environment.{{ key }}</span>
            <span class="text-muted">{{ t().instance.resources.hidden }}</span>
          </div>
        }
      </div>
      @if (!editing()) {
        <corral-pager [pages]="configPages" [label]="t().instance.resources.configPages" />
      }
      @if (editing()) {
        <datalist id="config-keys">
          @for (k of configKeys(); track k.key) {
            <option [value]="k.key">{{ k.description }}</option>
          }
        </datalist>
        @if (configError()) {
          <corral-alert tone="danger">{{ configError() }}</corral-alert>
        }
        <div class="flex flex-wrap items-center justify-between gap-2 border-t border-line-soft pt-3">
          <button corralButton size="sm" type="button" (click)="addRow()">{{ t().common.addKey }}</button>
          <div class="flex gap-2">
            <button corralButton type="button" [disabled]="running() === 'config'" (click)="discard()">{{ t().common.discard }}</button>
            <button corralButton="primary" type="button" [busy]="running() === 'config'" [disabled]="!!running() || !changes()" (click)="saveConfig()">
              {{ running() === 'config' ? t().common.saving : t().instance.resources.saveChanges(changes()) }}
            </button>
          </div>
        </div>
      }
    </section>
    <section class="flex flex-col gap-3 rounded-panel border border-line bg-surface p-5">
      <div class="flex flex-wrap items-center justify-between gap-2">
        <h2 class="text-section">{{ t().instance.resources.devices }}</h2>
        @if (editable() && !editingDevices()) {
          <button corralButton size="sm" type="button" (click)="startEditingDevices()">{{ t().common.edit }}</button>
        }
      </div>
      @if (editingDevices()) {
        <corral-device-rows [(rows)]="deviceRows" [refused]="fixedDevice" />
        @if (devicesError()) {
          <corral-alert tone="danger">{{ devicesError() }}</corral-alert>
        }
        <div class="flex flex-wrap justify-end gap-2 border-t border-line-soft pt-3">
          <button corralButton type="button" [disabled]="running() === 'devices'" (click)="discardDevices()">{{ t().common.discard }}</button>
          <button corralButton="primary" type="button" [busy]="running() === 'devices'" [disabled]="!!running() || !deviceChanges()" (click)="saveDevices()">
            {{ running() === 'devices' ? t().common.saving : t().instance.resources.saveDevices }}
          </button>
        </div>
      }
      <ul class="flex flex-col text-small">
        @for (device of deviceOrigins(); track device.name) {
          @if (!editingDevices() || device.origin) {
            <li class="flex flex-wrap items-baseline gap-2 border-t border-line-soft py-2 first:border-t-0">
              <span class="font-mono">{{ device.name }}</span>
              <span class="text-meta text-muted">{{ device.type }}{{ device.origin ? ' · ' + device.origin : '' }}</span>
            </li>
          }
        } @empty {
          <li class="text-muted">{{ t().instance.resources.noDevices }}</li>
        }
      </ul>
    </section>
  `,
})
export class InstanceResourcesComponent {
  private readonly api = inject(ApiService);
  private readonly actions = inject(InstanceActions);
  protected readonly t = t;

  readonly detail = input.required<InstanceDetail>();
  /** An admin on an unmanaged instance; a stack's config stays with its manifest. */
  readonly editable = input(false);

  protected readonly running = this.actions.running;

  protected readonly editing = signal(false);
  protected readonly rows = signal<ConfigRow[]>([]);
  protected readonly configPages = new Pages(this.rows);
  protected readonly configError = signal('');
  protected readonly configKeys = signal<ConfigKey[]>([]);
  private about: (key: string) => ConfigKey | null = () => null;
  private removedKeys: string[] = [];

  protected readonly editingDevices = signal(false);
  protected deviceRows: DeviceRow[] = [];
  private originalDevices: DeviceRow[] = [];
  protected readonly devicesError = signal('');
  protected readonly fixedDevice = (name: string) => FIXED_DEVICES.includes(name);

  /** Every device with where it comes from, when that is not the instance itself. */
  protected readonly deviceOrigins = computed(() => {
    const d = this.detail();
    return Object.entries(d.devices).map(([name, options]) => ({
      name,
      type: options['type'] ?? '',
      origin: !d.own_devices.includes(name) ? t().instance.resources.fromProfile : FIXED_DEVICES.includes(name) ? t().instance.resources.clusterNetworkPool : '',
    }));
  });

  constructor() {
    effect(() => {
      const detail = this.detail();
      if (!this.editing()) {
        untracked(() => this.resetRows(detail));
      }
    });
  }

  private resetRows(detail: InstanceDetail): void {
    this.removedKeys = [];
    this.rows.set(Object.entries(detail.config).map(([key, value]) => ({ key, value, original: value })));
  }

  protected locked(key: string): boolean {
    return LOCKED.test(key);
  }

  protected startEditing(): void {
    this.configError.set('');
    this.editing.set(true);
    if (!this.configKeys().length) {
      void this.loadConfigKeys();
    }
  }

  /** Incus's own list for this version, for completion and descriptions. Without it, editing
   * still works: Incus checks every key on save. */
  private async loadConfigKeys(): Promise<void> {
    try {
      const keys = (await this.api.configKeys()).keys;
      this.about = describeKeys(keys);
      this.configKeys.set(keys);
    } catch {
      this.configKeys.set([]);
    }
  }

  protected describeKey(key: string): ConfigKey | null {
    return this.about(key);
  }

  protected discard(): void {
    this.configError.set('');
    this.editing.set(false);
  }

  protected addRow(): void {
    this.rows.update((rows) => [...rows, { key: '', value: '', original: null }]);
  }

  protected removeRow(index: number): void {
    const row = this.rows()[index];
    if (row.original !== null) {
      this.removedKeys.push(row.key);
    }
    this.rows.update((rows) => rows.filter((_, i) => i !== index));
  }

  /** A method, not a computed: ngModel edits the rows in place, which no signal sees. */
  protected changes(): number {
    return this.removedKeys.length + this.rows().filter((r) => !!r.key.trim() && r.value !== r.original).length;
  }

  protected async saveConfig(): Promise<void> {
    const set: Record<string, string> = {};
    for (const row of this.rows()) {
      if (row.key.trim() && row.value !== row.original) {
        set[row.key.trim()] = row.value;
      }
    }
    const { project, name } = this.detail();
    const ok = await this.actions.run('config', this.configError,
      () => this.api.instanceConfig(project, name, { set, unset: [...this.removedKeys] }), t().instance.resources.configSaved);
    if (ok) {
      this.editing.set(false);
    }
  }

  protected startEditingDevices(): void {
    const d = this.detail();
    this.originalDevices = deviceRows(d.devices, d.own_devices.filter((n) => !FIXED_DEVICES.includes(n)));
    this.deviceRows = this.originalDevices.map((row) => ({ ...row }));
    this.devicesError.set('');
    this.editingDevices.set(true);
  }

  protected discardDevices(): void {
    this.devicesError.set('');
    this.editingDevices.set(false);
  }

  /** A method, like `changes()`: the rows are edited in place. */
  protected deviceChanges(): { set: DeviceRow[]; unset: string[] } | null {
    const kept = new Set(this.deviceRows.map((r) => r.name));
    const unset = this.originalDevices.map((r) => r.name).filter((name) => !kept.has(name));
    const set = this.deviceRows.filter((r) => r.original !== `${r.type}\n${r.options}`);
    return set.length || unset.length ? { set, unset } : null;
  }

  protected async saveDevices(): Promise<void> {
    const changes = this.deviceChanges()!;
    const set = devicesOf(changes.set);
    if (typeof set === 'string') {
      this.devicesError.set(set);
      return;
    }
    if (Object.keys(set).some(this.fixedDevice)) {
      this.devicesError.set(t().instance.resources.fixedDevices);
      return;
    }
    const { project, name } = this.detail();
    const ok = await this.actions.run('devices', this.devicesError,
      () => this.api.instanceDevices(project, name, { set, unset: changes.unset }), t().instance.resources.devicesSaved);
    if (ok) {
      this.editingDevices.set(false);
    }
  }
}
