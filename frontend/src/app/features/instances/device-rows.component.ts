import { ChangeDetectionStrategy, Component, input, model } from '@angular/core';
import { FormsModule } from '@angular/forms';

import { t } from '../../core/i18n';
import { CORRAL_UI } from '../../shared/ui';
import { DEVICE_TYPES, DeviceRow, deviceReachesHost, parseOptions, refusedDevice } from './advanced';

/**
 * Devices as rows: a name, a type and the options as `key=value` lines. A device read from Incus
 * keeps its name (renaming is removing and adding); the parent decides what the rows mean.
 */
@Component({
  selector: 'corral-device-rows',
  imports: [FormsModule, ...CORRAL_UI],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    @for (row of rows(); track $index) {
      <div class="grid gap-2 border-t border-line-soft py-3 first:border-t-0 sm:grid-cols-[10rem_9rem_1fr_auto] sm:items-start">
        @if (row.original === null) {
          <input corralControl class="font-mono" [attr.aria-label]="t().instance.devices.nameOf($index + 1)"
                 [placeholder]="t().instance.devices.namePlaceholder" [(ngModel)]="row.name" />
        } @else {
          <span class="py-1.5 font-mono text-small">{{ row.name }}</span>
        }
        <select corralControl [attr.aria-label]="t().instance.devices.typeOf(row.name)" [(ngModel)]="row.type">
          @for (kind of types; track kind.type) { <option [value]="kind.type">{{ kind.type }}</option> }
        </select>
        <div class="flex flex-col gap-1">
          <textarea corralControl rows="3" class="font-mono text-small" [attr.aria-label]="t().instance.devices.optionsOf(row.name)"
                    [placeholder]="hint(row.type)" [(ngModel)]="row.options"></textarea>
          @let problem = problemOf(row);
          @if (problem) {
            <span class="text-meta text-danger">{{ problem }}</span>
          } @else if (reachesHost(row)) {
            <span class="text-meta text-warning">{{ t().common.reachesHost }}</span>
          }
        </div>
        <button corralButton="ghost" size="sm" type="button" (click)="remove($index)">{{ t().common.remove }}</button>
      </div>
    }
    <div class="pt-2">
      <button corralButton size="sm" type="button" (click)="add()">{{ t().instance.devices.add }}</button>
    </div>
  `,
})
export class DeviceRowsComponent {
  readonly rows = model.required<DeviceRow[]>();
  /** Names the parent keeps for itself, shown as refused (the manifest's `root`, `eth0`, `vol-*`). */
  readonly refused = input<(name: string) => boolean>(refusedDevice);
  protected readonly types = DEVICE_TYPES;
  protected readonly t = t;

  protected hint(type: string): string {
    if (type === 'disk') {
      return t().instance.devices.diskHint;
    }
    return DEVICE_TYPES.find((d) => d.type === type)?.hint ?? t().instance.devices.optionsHint;
  }

  protected problemOf(row: DeviceRow): string {
    const name = row.name.trim();
    if (name && row.original === null && this.refused()(name)) {
      return t().instance.devices.setByCorral(name);
    }
    if (name && this.rows().filter((r) => r.name.trim() === name).length > 1) {
      return t().instance.devices.twice(name);
    }
    const options = parseOptions(row.options);
    return typeof options === 'string' ? options : '';
  }

  protected reachesHost(row: DeviceRow): boolean {
    const options = parseOptions(row.options);
    return typeof options !== 'string' && deviceReachesHost(row.type, options);
  }

  protected add(): void {
    this.rows.set([...this.rows(), { name: '', type: 'disk', options: '', original: null }]);
  }

  protected remove(index: number): void {
    this.rows.set(this.rows().filter((_, i) => i !== index));
  }
}
