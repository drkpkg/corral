import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  computed,
  effect,
  inject,
  input,
  signal,
  untracked,
} from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Router, RouterLink } from '@angular/router';

import { apiErrorMessage } from '../../core/api-error';
import { ConfigKey, DisplayProtocol, InstanceDetail, InstanceHistoryEntry } from '../../core/api-types';
import { DeviceRow, deviceRows, devicesOf } from './advanced';
import { describeKeys } from './config-keys';
import { DeviceRowsComponent } from './device-rows.component';
import { InstanceFilesComponent } from './files.component';
import { InstanceLogsComponent } from './logs.component';
import { imageOf } from './new-instance';
import { ApiService } from '../../core/api.service';
import { AuthService } from '../../core/auth.service';
import { EventsService } from '../../core/events.service';
import { t } from '../../core/i18n';
import { MonitorService } from '../../core/monitor.service';
import {
  UNKNOWN,
  formatAbsolute,
  formatBitrate,
  formatBytes,
  formatCores,
  formatNumber,
  formatUsedOf,
  formatWhen,
} from '../../shared/format';
import { CORRAL_UI, IconName, Pages, SparklineComponent, TabItem, ToastService } from '../../shared/ui';
import { WarningsComponent } from '../../shared/warnings.component';

// State, config and snapshots; the metrics come live from the monitor, and an Incus event about
// this instance reads it again at once.
const POLL_MS = 10000;
const LOCKED = /^(image\.|volatile\.|user\.corral\.)/;
// The root disk and the NIC are the cluster's stack pool and network (ADR 0014, ADR 0017).
const FIXED_DEVICES = ['root', 'eth0'];
const DISPLAY_PROTOCOLS: Record<DisplayProtocol, string> = {
  kasmvnc: 'KasmVNC', selkies: 'Selkies', 'moonlight-web': 'Moonlight Web', novnc: 'noVNC', guacamole: 'Guacamole',
};
type StateAction = 'start' | 'stop' | 'restart' | 'freeze' | 'unfreeze';

interface ConfigRow {
  key: string;
  value: string;
  original: string | null;
}

/**
 * One instance (docs/design.md, "05 · Detalle de instancia"), managed or not (ADR 0015): its
 * header with the actions its state allows, and eight tabs in a fixed order (nine for an admin,
 * with Archivos). A stack's
 * instance keeps its config and its existence in the manifest.
 */
@Component({
  selector: 'corral-instance',
  imports: [FormsModule, RouterLink, SparklineComponent, WarningsComponent, InstanceFilesComponent, InstanceLogsComponent, DeviceRowsComponent, ...CORRAL_UI],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <nav [attr.aria-label]="t().instance.breadcrumb" class="flex items-center gap-2 text-small text-muted">
      <a routerLink="/instances" class="text-accent hover:underline">{{ t().shell.nav.instances }}</a>
      <span aria-hidden="true">/</span>
      <span aria-current="page" class="font-mono text-ink">{{ name() }}</span>
    </nav>

    @if (detail(); as d) {
      <header class="flex flex-wrap items-start justify-between gap-4">
        <div class="flex items-start gap-3">
          <span class="grid size-11 shrink-0 place-items-center rounded-card border border-line bg-surface text-ink-soft"
                [title]="d.type === 'virtual-machine' ? t().common.virtualMachine : t().common.container">
            <svg viewBox="0 0 20 20" class="size-5" aria-hidden="true">
              @if (d.type === 'virtual-machine') {
                <path d="M3 4h14v9H3zM7 16h6M10 13v3" class="fill-none stroke-current" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" />
              } @else {
                <path d="M10 2.5l7 3.5v8l-7 3.5-7-3.5V6zM3 6l7 3.5L17 6M10 9.5v8" class="fill-none stroke-current" stroke-width="1.5" stroke-linejoin="round" />
              }
            </svg>
          </span>
          <div class="flex flex-col gap-1">
            <div class="flex flex-wrap items-center gap-2.5">
              <h1 class="font-mono text-title text-ink max-sm:text-[1.5rem]">{{ d.name }}</h1>
              <corral-status-pill kind="instance" [status]="d.status" aria-live="polite" />
            </div>
            <p class="text-small text-muted">
              {{ d.type === 'virtual-machine' ? t().common.virtualMachine : t().common.container }}{{ d.image ? ' · ' + d.image : '' }}
              · <span class="font-mono">{{ d.member }}</span> · {{ t().instance.header.project(d.project) }}
              @if (d.managed) {
                · {{ t().common.stack }} @if (d.stack?.name) { <a [routerLink]="['/stacks', d.stack!.name]" class="text-accent hover:underline">{{ d.stack!.name }}</a> } @else { {{ d.stack?.id }} }
              } @else {
                · <corral-badge tone="neutral">{{ t().common.unmanaged }}</corral-badge>
              }
            </p>
          </div>
        </div>
        <div class="flex flex-wrap items-center gap-1.5">
          @if (auth.can('operator')) {
            @for (action of stateActions(); track action.id) {
              <button [corralButton]="action.primary ? 'primary' : ''" size="icon" type="button" [corralTooltip]="label(action.id, action.label)"
                      [busy]="running() === action.id" [disabled]="!!running()" (click)="state(action.id)">
                <corral-icon [name]="running() === action.id ? 'refresh' : action.icon" [class.corral-spin]="running() === action.id" />
              </button>
            }
          }
          @if (auth.can('admin') && d.status === 'Running') {
            <span class="mx-1 h-6 w-px bg-line" aria-hidden="true"></span>
            <a corralButton size="icon" [href]="terminalUrl()" target="_blank" rel="noopener" [corralTooltip]="t().instance.header.openTerminal">
              <corral-icon name="terminal" />
            </a>
            @if (d.displays.length) {
              <div class="relative">
                <button corralButton size="icon" type="button" [corralTooltip]="t().instance.header.openScreen" [attr.aria-expanded]="screenMenu()" (click)="screenMenu.set(!screenMenu())">
                  <corral-icon name="screen" />
                </button>
                @if (screenMenu()) {
                  <div role="menu" class="absolute right-0 z-20 mt-1 w-64 rounded-card border border-line bg-surface p-1 shadow-raised">
                    @if (d.type === 'virtual-machine') {
                      <a role="menuitem" class="flex h-9 w-full items-center rounded-control px-3 text-small hover:bg-sunken"
                         [href]="vgaUrl()" target="_blank" rel="noopener" (click)="screenMenu.set(false)">SPICE <span class="ml-auto text-meta text-muted">{{ t().instance.header.spiceConsole }}</span></a>
                    }
                    @for (display of d.displays; track display.url) {
                      <a role="menuitem" class="flex h-9 w-full items-center rounded-control px-3 text-small hover:bg-sunken"
                         [href]="display.url" target="_blank" rel="noopener" (click)="screenMenu.set(false)">{{ protocolLabel(display.protocol) }} <span class="ml-auto font-mono text-meta text-muted">{{ display.host }}</span></a>
                    }
                  </div>
                }
              </div>
            } @else if (d.type === 'virtual-machine') {
              <a corralButton size="icon" [href]="vgaUrl()" target="_blank" rel="noopener" [corralTooltip]="t().instance.header.openSpice">
                <corral-icon name="screen" />
              </a>
            }
          }
          @if (!d.managed && auth.can('admin')) {
            <div class="relative">
              <button corralButton size="icon" type="button" [corralTooltip]="t().instance.header.moreActions" [attr.aria-expanded]="menu()" (click)="menu.set(!menu())">
                <corral-icon name="more" />
              </button>
              @if (menu()) {
                <div role="menu" class="absolute right-0 z-20 mt-1 w-56 rounded-card border border-line bg-surface p-1 shadow-raised">
                  @for (item of menuItems; track item) {
                    <button type="button" role="menuitem" class="flex h-9 w-full items-center rounded-control px-3 text-left text-small hover:bg-sunken"
                            (click)="openDialog(item)">{{ t().instance.menu[item] }}</button>
                  }
                  <button type="button" role="menuitem" class="flex h-9 w-full items-center rounded-control px-3 text-left text-small text-danger hover:bg-danger-bg"
                          (click)="menu.set(false); typedDelete = ''; deleting.set(true)">{{ t().instance.menu.delete }}</button>
                </div>
              }
            </div>
          }
        </div>
      </header>

      @if (error()) {
        <corral-alert tone="danger" [heading]="t().common.incusRefused">
          <span>{{ error() }}</span>
          <button corralButton size="sm" type="button" class="ml-auto" (click)="error.set('')">{{ t().common.close }}</button>
        </corral-alert>
      }

      <corral-tabs [tabs]="tabs()" [(selected)]="tab" [label]="t().instance.sections" />

      @switch (tab()) {
        @case ('summary') {
          <div class="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
            <corral-metric-card label="CPU" [state]="liveState()" [value]="cpuValue()" [of]="cpuOf()"
                                [share]="cpuShare()" [note]="d.status !== 'Running' ? t().instance.summary.onlyRunning : ''">
              <corral-sparkline series="cpu" [values]="series('cpu')" [max]="live()?.cpus ?? null" [label]="t().common.last10Minutes('CPU')" />
            </corral-metric-card>
            <corral-metric-card [label]="t().instance.summary.memory" [state]="liveState()" [value]="memory().value" [of]="memory().of"
                                [share]="memoryShare()" [note]="memoryNote()">
              <corral-sparkline series="memory" [values]="series('memory_used')" [max]="limitBytes()" [label]="t().common.last10Minutes(t().instance.summary.memory)" />
            </corral-metric-card>
            <corral-metric-card [label]="t().instance.summary.rootDisk" [value]="bytes(live()?.disk_root ?? d.state.disk['root'] ?? null)"
                                [of]="rootSize() ? t().format.of(rootSize()) : ''" [state]="d.state.disk['root'] == null && !live() ? 'nodata' : 'ok'"
                                [note]="t().instance.summary.io(rate(live()?.read), rate(live()?.written))" />
            <corral-metric-card [label]="t().instance.summary.network" [state]="liveState()" [value]="'↓ ' + bitrate(live()?.rx)" [of]="'↑ ' + bitrate(live()?.tx)"
                                [note]="addresses() || t().instance.summary.noAddress">
              <corral-net-chart [rx]="series('rx')" [tx]="series('tx')" [label]="t().instance.summary.instanceNetwork" />
            </corral-metric-card>
          </div>
          @if (d.warnings?.length) {
            <corral-card [heading]="t().instance.summary.warnings">
              <corral-warnings [warnings]="d.warnings!" [showEntity]="false" (changed)="refresh()" />
            </corral-card>
          }
          <corral-card [heading]="t().common.details">
            <dl class="grid gap-x-6 sm:grid-cols-2">
              @for (item of facts(); track item.label) {
                <div class="grid grid-cols-[10rem_1fr] gap-3 border-t border-line-soft py-2 text-small">
                  <dt class="text-muted">{{ item.label }}</dt>
                  <dd [class.font-mono]="item.mono" [title]="item.title ?? ''">{{ item.value }}</dd>
                </div>
              }
            </dl>
          </corral-card>
        }

        @case ('logs') {
          <corral-instance-logs [project]="d.project" [name]="d.name" [vm]="d.type === 'virtual-machine'" [running]="d.status === 'Running'" />
        }

        @case ('resources') {
          <section class="flex flex-col gap-3 rounded-panel border border-line bg-surface p-5">
            <div class="flex flex-wrap items-center justify-between gap-2">
              <h2 class="text-section">{{ t().instance.resources.config }}</h2>
              @if (editable() && !editing()) {
                <button corralButton size="sm" type="button" (click)="startEditing()">{{ t().common.edit }}</button>
              }
            </div>
            @if (d.managed) {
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
              <div class="flex flex-wrap items-center justify-between gap-2 border-t border-line-soft pt-3">
                <button corralButton size="sm" type="button" (click)="addRow()">{{ t().common.addKey }}</button>
                <div class="flex gap-2">
                  <button corralButton type="button" (click)="discard()">{{ t().common.discard }}</button>
                  <button corralButton="primary" type="button" [busy]="saving()" [disabled]="saving() || !changes()" (click)="saveConfig()">
                    {{ saving() ? t().common.saving : t().instance.resources.saveChanges(changes()) }}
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
              <div class="flex flex-wrap justify-end gap-2 border-t border-line-soft pt-3">
                <button corralButton type="button" (click)="editingDevices.set(false)">{{ t().common.discard }}</button>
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
        }

        @case ('storage') {
          <section class="flex flex-col gap-2 rounded-panel border border-line bg-surface p-5">
            <h2 class="text-section">{{ t().instance.storage.disks }}</h2>
            @for (device of disks(); track device.name) {
              <div class="rounded-card border border-line-soft">
                <div class="flex flex-wrap items-center gap-3 px-4 py-3">
                  <div class="flex min-w-0 flex-1 flex-col">
                    <strong class="font-mono text-small">{{ device.name }}</strong>
                    <span class="text-meta text-muted">{{ device.summary }}</span>
                  </div>
                  <button corralButton="ghost" size="sm" type="button" [attr.aria-expanded]="open() === device.name"
                          (click)="open.set(open() === device.name ? '' : device.name)">{{ open() === device.name ? t().common.hide : t().common.details }}</button>
                </div>
                @if (open() === device.name) {
                  <pre class="border-t border-line-soft bg-sunken px-4 py-3 text-small">{{ device.raw }}</pre>
                }
              </div>
            } @empty {
              <p class="text-small text-muted">{{ t().instance.storage.noDisks }}</p>
            }
          </section>
        }

        @case ('network') {
          <section class="flex flex-col gap-3 rounded-panel border border-line bg-surface p-5">
            <h2 class="text-section">{{ t().instance.network.interfaces }}</h2>
            @for (device of nics(); track device.name) {
              <div class="rounded-card border border-line-soft">
                <div class="flex flex-wrap items-center gap-3 px-4 py-3">
                  <div class="flex min-w-0 flex-1 flex-col">
                    <span class="flex items-baseline gap-2"><strong class="font-mono text-small">{{ device.name }}</strong>@if (device.type === 'proxy') { <span class="text-meta text-muted" translate="no">proxy</span> }</span>
                    <span class="text-meta text-muted">{{ device.summary }}</span>
                  </div>
                  <button corralButton="ghost" size="sm" type="button" [attr.aria-expanded]="open() === device.name"
                          (click)="open.set(open() === device.name ? '' : device.name)">{{ open() === device.name ? t().common.hide : t().common.details }}</button>
                </div>
                @if (open() === device.name) {
                  <pre class="border-t border-line-soft bg-sunken px-4 py-3 text-small">{{ device.raw }}</pre>
                }
              </div>
            }
            <div class="flex flex-col gap-2 border-t border-line-soft pt-3">
              <h3 class="text-small font-semibold">{{ t().instance.network.traffic }}</h3>
              <corral-net-chart [rx]="series('rx')" [tx]="series('tx')" [label]="t().instance.summary.instanceNetwork" />
              <p class="text-meta text-muted">{{ t().instance.network.addresses }} <span class="font-mono">{{ addresses() || t().instance.network.noAddresses }}</span></p>
            </div>
            @if (nicCounters().length) {
              <div class="flex flex-col gap-2 border-t border-line-soft pt-3">
                <h3 class="text-small font-semibold">{{ t().instance.network.counters }}</h3>
                <div class="overflow-x-auto">
                  <table corralTable>
                    <thead>
                      <tr corralTr>
                        <th corralTh>{{ t().instance.network.interface }}</th>
                        <th corralTh class="text-right">{{ t().instance.network.received }}</th>
                        <th corralTh class="text-right">{{ t().instance.network.sent }}</th>
                        <th corralTh class="text-right">{{ t().instance.network.errors }}</th>
                        <th corralTh class="text-right">{{ t().instance.network.dropped }}</th>
                      </tr>
                    </thead>
                    <tbody>
                      @for (nic of nicCounters(); track nic.name) {
                        <tr corralTr>
                          <td corralTd>
                            <span class="font-mono font-medium">{{ nic.name }}</span>
                            <span class="block text-meta text-muted">
                              {{ nic.summary }}@if (nic.host_name) { · <span class="font-mono">{{ nic.host_name }}</span> {{ t().instance.network.onNode }} }
                            </span>
                          </td>
                          <td corralTd class="text-right">{{ bytes(nic.bytes_received) }}<span class="block text-meta text-muted">{{ t().instance.network.packets(count(nic.packets_received)) }}</span></td>
                          <td corralTd class="text-right">{{ bytes(nic.bytes_sent) }}<span class="block text-meta text-muted">{{ t().instance.network.packets(count(nic.packets_sent)) }}</span></td>
                          <td corralTd class="text-right" [class.text-danger]="!!nic.errors_received || !!nic.errors_sent">
                            {{ count(nic.errors_received) }} / {{ count(nic.errors_sent) }}
                          </td>
                          <td corralTd class="text-right" [class.text-warning]="!!nic.packets_dropped_inbound || !!nic.packets_dropped_outbound">
                            {{ count(nic.packets_dropped_inbound) }} / {{ count(nic.packets_dropped_outbound) }}
                          </td>
                        </tr>
                      }
                    </tbody>
                  </table>
                </div>
                <p class="text-meta text-muted">{{ t().instance.network.totalsSince }}</p>
              </div>
            }
          </section>
        }

        @case ('snapshots') {
          <section class="flex flex-col gap-3 rounded-panel border border-line bg-surface p-5">
            <h2 class="text-section">{{ t().instance.snapshots.title }}</h2>
            @if (auth.can('operator')) {
              <!-- Buttons drop by the label's height (20 px and the field's 6 px gap), so they
                   line up with the input and not with the hint under it. -->
              <form ngNativeValidate class="flex flex-wrap items-start gap-2" (ngSubmit)="snapshot()">
                <corral-field [label]="t().instance.snapshots.name" controlId="snapshot-name" [hint]="t().common.nameChars">
                  <input corralControl id="snapshot-name" name="snapshot" class="w-64 font-mono" [placeholder]="t().instance.snapshots.namePlaceholder" [(ngModel)]="snapshotName" />
                </corral-field>
                <div class="pt-6.5">
                  <button corralButton="primary" type="submit" [busy]="running() === 'snapshot'" [disabled]="!!running() || !snapshotName">
                    {{ running() === 'snapshot' ? t().common.creating : t().instance.snapshots.create }}
                  </button>
                </div>
              </form>
            }
            <div class="flex flex-col gap-3 rounded-card border border-line-soft p-4">
              <h3 class="text-small font-semibold">{{ t().instance.snapshots.schedule }}</h3>
              @if (editable()) {
                <form ngNativeValidate class="flex flex-wrap items-start gap-3" (ngSubmit)="saveSchedule()">
                  <corral-field [label]="t().instance.snapshots.every" controlId="schedule-every">
                    <select corralControl id="schedule-every" name="every" class="w-44" [(ngModel)]="schedule.every">
                      @for (option of scheduleOptions(); track option.value) { <option [value]="option.value">{{ option.label }}</option> }
                    </select>
                  </corral-field>
                  @if (schedule.every === 'cron') {
                    <corral-field [label]="t().instance.snapshots.cron" controlId="schedule-cron" [hint]="t().instance.snapshots.cronHint">
                      <input corralControl id="schedule-cron" name="cron" class="w-40 font-mono" [(ngModel)]="schedule.cron" />
                    </corral-field>
                  }
                  <corral-field [label]="t().instance.snapshots.expiry" controlId="schedule-expiry" [hint]="t().instance.snapshots.expiryHint">
                    <input corralControl id="schedule-expiry" name="expiry" class="w-28 font-mono" [(ngModel)]="schedule.expiry" />
                  </corral-field>
                  <label class="flex items-center gap-2 pt-7 text-small">
                    <input type="checkbox" name="stopped" [(ngModel)]="schedule.stopped" /> {{ t().instance.snapshots.alsoStopped }}
                  </label>
                  <div class="pt-6.5">
                    <button corralButton="primary" type="submit" [busy]="running() === 'config'" [disabled]="!!running() || !scheduleChanges()">{{ t().common.save }}</button>
                  </div>
                </form>
              } @else {
                <p class="text-small text-muted">
                  {{ d.config['snapshots.schedule'] ? t().instance.snapshots.everyValue(d.config['snapshots.schedule']) : t().instance.snapshots.unscheduled }}{{ d.config['snapshots.expiry'] ? ' · ' + t().instance.snapshots.expireAfter(d.config['snapshots.expiry']) : '' }}{{ d.managed ? ' · ' + t().instance.snapshots.inManifest : '' }}
                </p>
              }
            </div>
            <ul class="divide-y divide-line-soft">
              @for (snap of snapshotPages.items(); track snap.name) {
                <li class="flex flex-wrap items-center justify-between gap-2 py-2.5">
                  <div>
                    <span class="font-mono text-small font-medium">{{ snap.name }}</span>
                    <p class="text-meta text-muted"><span [title]="absolute(snap.created_at)">{{ when(snap.created_at) }}</span>{{ snap.expires_at ? ' · ' + t().instance.expires(absolute(snap.expires_at)) : '' }}</p>
                  </div>
                  <div class="flex gap-2">
                    @if (auth.can('admin')) {
                      <button corralButton size="sm" type="button" (click)="restoring.set(snap.name); typedRestore = ''">{{ t().instance.snapshots.restoreEllipsis }}</button>
                    }
                    @if (auth.can('operator')) {
                      <button corralButton="ghost" size="sm" type="button" [disabled]="!!running()" (click)="deleteSnapshot(snap.name)">{{ t().common.delete }}</button>
                    }
                  </div>
                </li>
              } @empty {
                <li class="py-6 text-center text-small text-muted">{{ t().instance.snapshots.empty }}</li>
              }
            </ul>
            <corral-pager [pages]="snapshotPages" [label]="t().instance.snapshots.pages" />
          </section>
        }

        @case ('backups') {
          <section class="flex flex-col gap-3 rounded-panel border border-line bg-surface p-5">
            <h2 class="text-section">{{ t().instance.backups.title }}</h2>
            <p class="text-small text-muted">{{ t().instance.backups.note }}</p>
            @if (auth.can('operator')) {
              <form ngNativeValidate class="flex flex-wrap items-start gap-2" (ngSubmit)="backup()">
                <corral-field [label]="t().common.name" controlId="backup-name" [hint]="t().common.nameChars">
                  <input corralControl id="backup-name" name="backup" class="w-56 font-mono" [(ngModel)]="backupName" />
                </corral-field>
                <corral-field [label]="t().instance.backups.expiresIn" controlId="backup-hours">
                  <select corralControl id="backup-hours" name="hours" class="w-36" [(ngModel)]="backupHours">
                    <option [ngValue]="1">{{ t().instance.backups.hour }}</option>
                    <option [ngValue]="24">{{ t().instance.backups.day }}</option>
                    <option [ngValue]="168">{{ t().instance.backups.week }}</option>
                    <option [ngValue]="720">{{ t().instance.backups.days30 }}</option>
                  </select>
                </corral-field>
                <div class="pt-6.5">
                  <button corralButton="primary" type="submit" [busy]="running() === 'backup'" [disabled]="!!running() || !backupName">
                    {{ running() === 'backup' ? t().common.creating : t().instance.backups.create }}
                  </button>
                </div>
              </form>
            }
            <ul class="divide-y divide-line-soft">
              @for (b of backupPages.items(); track b.name) {
                <li class="flex flex-wrap items-center justify-between gap-2 py-2.5">
                  <div>
                    <span class="font-mono text-small font-medium">{{ b.name }}</span>
                    <p class="text-meta text-muted"><span [title]="absolute(b.created_at)">{{ when(b.created_at) }}</span>{{ b.expires_at ? ' · ' + t().instance.expires(absolute(b.expires_at)) : '' }}</p>
                  </div>
                  <div class="flex gap-2">
                    @if (auth.can('admin')) {
                      <a corralButton size="sm" [href]="backupUrl(b.name)" download>{{ t().common.download }}</a>
                    }
                    @if (auth.can('operator')) {
                      <button corralButton="ghost" size="sm" type="button" [disabled]="!!running()" (click)="deleteBackup(b.name)">{{ t().common.delete }}</button>
                    }
                  </div>
                </li>
              } @empty {
                <li class="py-6 text-center text-small text-muted">{{ t().instance.backups.empty }}</li>
              }
            </ul>
            <corral-pager [pages]="backupPages" [label]="t().instance.backups.pages" />
          </section>
        }

        @case ('files') {
          <corral-instance-files [project]="d.project" [name]="d.name" [managed]="d.managed" />
        }

        @case ('activity') {
          <section class="rounded-panel border border-line bg-surface">
            <ol class="divide-y divide-line-soft">
              @for (entry of historyPages.items(); track $index) {
                <li class="flex items-start gap-3 px-5 py-3">
                  <span class="mt-1.5 size-2.5 shrink-0 rounded-full" aria-hidden="true"
                        [class.bg-success]="entry.outcome === 'succeeded'" [class.bg-danger]="entry.outcome === 'failed' || entry.outcome === 'refused'"
                        [class.bg-line-strong]="entry.outcome === 'unknown'"></span>
                  <div class="flex min-w-0 flex-1 flex-col">
                    <span class="text-small"><strong class="font-semibold">{{ actionLabel(entry) }}</strong> {{ t().common.by(entry.principal) }}</span>
                    @if (entry.detail || (entry.outcome !== 'succeeded' && entry.message)) {
                      <span class="text-meta text-muted">{{ entry.detail }}{{ entry.detail && entry.outcome !== 'succeeded' && entry.message ? ' · ' : '' }}{{ entry.outcome !== 'succeeded' ? entry.message : '' }}</span>
                    }
                  </div>
                  <time class="shrink-0 text-meta text-muted" [attr.datetime]="entry.at" [title]="absolute(entry.at)">{{ when(entry.at) }}</time>
                </li>
              } @empty {
                <li class="px-5 py-8 text-center text-small text-muted">{{ t().instance.activity.empty }}</li>
              }
            </ol>
            <corral-pager [pages]="historyPages" [label]="t().instance.activity.pages" />
          </section>
        }
      }

      <corral-dialog [heading]="t().instance.dialogs.deleteHeading(d.name)" [open]="deleting()" (closed)="deleting.set(false)">
        <div class="flex flex-col gap-1 text-small">
          <span>{{ t().instance.dialogs.deletePermanent }}</span>
          <span>· {{ t().instance.dialogs.rootDisk(rootSize()) }}</span>
          <span>· {{ t().instance.dialogs.snapshots(d.snapshots.length) }}</span>
          @if (volumes().length) {
            <span class="text-muted">{{ t().instance.dialogs.volumesKept(volumes().join(', ')) }}</span>
          }
        </div>
        <form ngNativeValidate class="flex flex-col gap-4" (ngSubmit)="remove()">
          <corral-field [label]="t().common.typeToConfirm(d.name)" controlId="confirm-delete">
            <input corralControl id="confirm-delete" name="confirm" class="font-mono" autocomplete="off" [(ngModel)]="typedDelete" />
          </corral-field>
          <div class="flex justify-end gap-2">
            <button corralButton type="button" (click)="deleting.set(false)">{{ t().common.cancel }}</button>
            <button corralButton="danger" type="submit" [busy]="running() === 'delete'" [disabled]="typedDelete !== d.name || !!running()">
              {{ running() === 'delete' ? t().common.deleting : t().instance.dialogs.deleteInstance }}
            </button>
          </div>
        </form>
      </corral-dialog>

      <corral-dialog [heading]="dialogHeading()" [open]="!!dialog()" (closed)="dialog.set('')">
        @if (dialog() !== 'copy' && d.status !== 'Stopped') {
          <corral-alert tone="warning">{{ t().instance.dialogs.onlyStopped }}</corral-alert>
        }
        <form ngNativeValidate class="flex flex-col gap-4" (ngSubmit)="submitDialog()">
          @switch (dialog()) {
            @case ('rename') {
              <corral-field [label]="t().instance.dialogs.rename.newName" controlId="new-name" [hint]="t().instance.dialogs.rename.hint">
                <input corralControl id="new-name" name="newName" class="font-mono" autocomplete="off" [(ngModel)]="newName" />
              </corral-field>
            }
            @case ('move') {
              <corral-field [label]="t().instance.dialogs.move.target" controlId="move-member" [hint]="t().instance.dialogs.move.hint">
                <select corralControl id="move-member" name="member" [(ngModel)]="targetMember">
                  @for (m of otherMembers(); track m) { <option [value]="m">{{ m }}</option> }
                </select>
              </corral-field>
            }
            @case ('copy') {
              <corral-field [label]="t().instance.dialogs.copy.name" controlId="copy-name" [hint]="t().instance.dialogs.copy.hint">
                <input corralControl id="copy-name" name="newName" class="font-mono" autocomplete="off" [(ngModel)]="newName" />
              </corral-field>
              <corral-field [label]="t().common.node" controlId="copy-member">
                <select corralControl id="copy-member" name="member" [(ngModel)]="targetMember">
                  @for (m of memberNames(); track m) { <option [value]="m">{{ m }}</option> }
                </select>
              </corral-field>
            }
            @case ('rebuild') {
              <p class="text-small">{{ t().instance.dialogs.rebuild.warning }}</p>
              <corral-field [label]="t().common.image" controlId="rebuild-image" [hint]="t().common.imageHint">
                <input corralControl id="rebuild-image" name="image" class="font-mono" autocomplete="off" [(ngModel)]="rebuildImage" />
              </corral-field>
              <corral-field [label]="t().common.typeToConfirm(d.name)" controlId="confirm-rebuild">
                <input corralControl id="confirm-rebuild" name="confirm" class="font-mono" autocomplete="off" [(ngModel)]="typedRebuild" />
              </corral-field>
            }
          }
          <div class="flex justify-end gap-2">
            <button corralButton type="button" (click)="dialog.set('')">{{ t().common.cancel }}</button>
            <button [corralButton]="dialog() === 'rebuild' ? 'danger' : 'primary'" type="submit" [busy]="running() === dialog()"
                    [disabled]="!!running() || !dialogReady()">{{ dialogAction() }}</button>
          </div>
        </form>
      </corral-dialog>

      <corral-dialog [heading]="t().instance.dialogs.restore.heading(restoring())" [open]="!!restoring()" (closed)="restoring.set('')">
        <p class="text-small">{{ t().instance.dialogs.restore.before }} <span class="font-mono">{{ d.name }}</span> {{ t().instance.dialogs.restore.after }}</p>
        <form ngNativeValidate class="flex flex-col gap-4" (ngSubmit)="restore()">
          <corral-field [label]="t().common.typeToConfirm(d.name)" controlId="confirm-restore">
            <input corralControl id="confirm-restore" name="confirm" class="font-mono" autocomplete="off" [(ngModel)]="typedRestore" />
          </corral-field>
          <div class="flex justify-end gap-2">
            <button corralButton type="button" (click)="restoring.set('')">{{ t().common.cancel }}</button>
            <button corralButton="danger" type="submit" [busy]="running() === 'restore'" [disabled]="typedRestore !== d.name || !!running()">
              {{ running() === 'restore' ? t().instance.dialogs.restore.busy : t().instance.dialogs.restore.action }}
            </button>
          </div>
        </form>
      </corral-dialog>
    } @else if (error()) {
      <corral-alert tone="danger">{{ error() }}</corral-alert>
    } @else {
      <div class="flex flex-col gap-3" aria-busy="true">
        <div class="corral-skeleton h-9 w-72 rounded-control bg-sunken"></div>
        <div class="corral-skeleton h-24 rounded-card bg-sunken"></div>
      </div>
    }
  `,
})
export class InstancePage {
  private readonly api = inject(ApiService);
  private readonly router = inject(Router);
  private readonly toasts = inject(ToastService);
  protected readonly auth = inject(AuthService);
  private readonly monitor = inject(MonitorService);
  protected readonly t = t;

  readonly project = input.required<string>();
  readonly name = input.required<string>();

  protected readonly detail = signal<InstanceDetail | null>(null);
  protected readonly history = signal<InstanceHistoryEntry[]>([]);
  protected readonly error = signal('');
  protected readonly running = signal('');
  protected readonly tab = signal('summary');
  protected readonly menu = signal(false);
  protected readonly screenMenu = signal(false);
  protected readonly deleting = signal(false);
  protected readonly restoring = signal('');
  protected readonly editing = signal(false);
  protected readonly saving = signal(false);
  protected readonly open = signal('');
  protected readonly rows = signal<ConfigRow[]>([]);
  protected readonly editingDevices = signal(false);
  protected deviceRows: DeviceRow[] = [];
  private originalDevices: DeviceRow[] = [];
  protected readonly fixedDevice = (name: string) => FIXED_DEVICES.includes(name);
  protected readonly configKeys = signal<ConfigKey[]>([]);
  private about: (key: string) => ConfigKey | null = () => null;
  protected snapshotName = '';
  protected backupName = '';
  protected schedule = { every: '', cron: '', expiry: '', stopped: false };
  protected readonly scheduleOptions = computed(() => {
    const o = t().instance.snapshots.options;
    return [
      { value: '', label: o.never }, { value: '@hourly', label: o.hourly },
      { value: '@daily', label: o.daily }, { value: '@weekly', label: o.weekly },
      { value: '@monthly', label: o.monthly }, { value: 'cron', label: o.cron },
    ];
  });
  protected backupHours = 24;
  protected readonly dialog = signal<'' | 'rename' | 'move' | 'copy' | 'rebuild'>('');
  protected readonly memberNames = signal<string[]>([]);
  protected readonly otherMembers = computed(() => this.memberNames().filter((m) => m !== this.detail()?.member));
  protected readonly menuItems = ['rename', 'move', 'copy', 'rebuild'] as const;
  protected newName = '';
  protected targetMember = '';
  protected rebuildImage = '';
  protected typedRebuild = '';
  protected typedDelete = '';
  protected typedRestore = '';
  private removedKeys: string[] = [];
  private timer: ReturnType<typeof setTimeout> | null = null;

  private readonly key = computed(() => `${this.project()}/${this.name()}`);
  protected readonly live = computed(() => this.monitor.latest()?.instances[this.key()] ?? null);
  protected readonly editable = computed(
    () => !!this.detail() && !this.detail()!.managed && this.auth.can('admin'),
  );

  protected readonly tabs = computed<TabItem[]>(() => {
    const labels = t().instance.tabs;
    return [
      { id: 'summary', label: labels.summary },
      { id: 'logs', label: labels.logs },
      { id: 'resources', label: labels.resources },
      { id: 'storage', label: labels.storage },
      { id: 'network', label: labels.network },
      { id: 'snapshots', label: labels.snapshots, count: this.detail()?.snapshots.length ?? null },
      { id: 'backups', label: labels.backups, count: this.detail()?.backups.length ?? null },
      ...(this.auth.can('admin') ? [{ id: 'files', label: labels.files }] : []),
      { id: 'activity', label: labels.activity },
    ];
  });

  protected readonly configPages = new Pages(this.rows);
  protected readonly snapshotPages = new Pages(computed(() => this.detail()?.snapshots ?? []));
  protected readonly backupPages = new Pages(computed(() => this.detail()?.backups ?? []));
  protected readonly historyPages = new Pages(this.history);

  /** The state changes the instance's status allows, as icon buttons in the header. */
  protected readonly stateActions = computed<{ id: StateAction; label: string; icon: IconName; primary: boolean }[]>(() => {
    const states = t().instance.states;
    switch (this.detail()?.status) {
      case 'Running':
        return [
          { id: 'restart', label: states.restart.label, icon: 'restart', primary: false },
          { id: 'freeze', label: states.freeze.label, icon: 'freeze', primary: false },
          { id: 'stop', label: states.stop.label, icon: 'stop', primary: false },
        ];
      case 'Frozen':
        return [{ id: 'unfreeze', label: states.unfreeze.label, icon: 'unfreeze', primary: true }];
      default:
        return [{ id: 'start', label: states.start.label, icon: 'play', primary: true }];
    }
  });

  protected readonly liveState = computed(() => {
    if (this.detail()?.status !== 'Running') {
      return 'nodata' as const;
    }
    return this.monitor.latest() ? (this.live() ? ('ok' as const) : ('nodata' as const)) : ('loading' as const);
  });

  protected readonly limitBytes = computed(() => {
    const total = this.live()?.memory_total ?? null;
    return this.detail()?.config['limits.memory'] ? total : null;
  });
  protected readonly cpuValue = computed(() => formatCores(this.live()?.cpu ?? null));
  protected readonly cpuOf = computed(() => {
    const cpus = this.live()?.cpus;
    return cpus ? t().format.of(`${cpus} CPU`) : '';
  });
  protected readonly cpuShare = computed(() => {
    const live = this.live();
    return live?.cpu != null && live.cpus ? live.cpu / live.cpus : null;
  });
  protected readonly memory = computed(() =>
    formatUsedOf(this.live()?.memory_used ?? null, this.limitBytes()),
  );
  protected readonly memoryShare = computed(() => {
    const used = this.live()?.memory_used;
    const limit = this.limitBytes();
    return used != null && limit ? used / limit : null;
  });
  protected readonly memoryNote = computed(() => {
    const oom = this.live()?.oom_kills;
    const unlimited = this.detail() && !this.detail()!.config['limits.memory'];
    return [unlimited ? t().instance.summary.noLimit : '', oom ? `${oom} OOM` : ''].filter(Boolean).join(' · ');
  });
  protected readonly rootSize = computed(() => this.detail()?.devices['root']?.['size'] ?? '');
  protected readonly addresses = computed(() =>
    Object.values(this.detail()?.state.network ?? {}).flatMap((nic) => nic.addresses).join(', '),
  );
  protected readonly nicCounters = computed(() =>
    Object.entries(this.detail()?.state.network ?? {})
      .map(([name, nic]) => ({
        name,
        ...nic,
        summary: [nic.state, nic.mtu ? `MTU ${nic.mtu}` : ''].filter(Boolean).join(' · '),
      }))
      .sort((a, b) => a.name.localeCompare(b.name)),
  );
  protected readonly disks = computed(() => this.devices().filter((d) => d.type === 'disk'));
  protected readonly nics = computed(() => this.devices().filter((d) => d.type !== 'disk'));
  protected readonly volumes = computed(() =>
    this.disks().filter((d) => d.name !== 'root' && d.source).map((d) => d.source as string),
  );

  private readonly devices = computed(() => {
    const m = t().instance.storage;
    return Object.entries(this.detail()?.devices ?? {}).map(([name, options]) => {
      const type = options['type'] ?? '';
      const summary =
        type === 'disk'
          ? [options['size'], options['pool'] ? m.pool(options['pool']) : '', options['source'] ? m.volume(options['source']) : '', options['path'] ? m.mountedAt(options['path']) : '']
              .filter(Boolean).join(' · ')
          : type === 'nic'
            ? [options['network'] ?? options['parent'], options['ipv4.address'], options['hwaddr']].filter(Boolean).join(' · ')
            : [options['listen'], options['connect']].filter(Boolean).join(' → ');
      return {
        name,
        type,
        source: options['source'],
        summary: summary || type,
        raw: Object.entries(options).map(([k, v]) => `${k} = ${v}`).join('\n'),
      };
    });
  });

  /** Every device with where it comes from, when that is not the instance itself. */
  protected readonly deviceOrigins = computed(() => {
    const d = this.detail();
    if (!d) {
      return [];
    }
    return Object.entries(d.devices).map(([name, options]) => ({
      name,
      type: options['type'] ?? '',
      origin: !d.own_devices.includes(name) ? t().instance.resources.fromProfile : FIXED_DEVICES.includes(name) ? t().instance.resources.clusterNetworkPool : '',
    }));
  });

  protected readonly facts = computed(() => {
    const d = this.detail();
    if (!d) {
      return [];
    }
    const c = t().common;
    const m = t().instance.summary;
    return [
      { label: c.type, value: d.type === 'virtual-machine' ? c.virtualMachine : c.container, mono: false },
      { label: c.image, value: d.image ?? UNKNOWN, mono: false },
      { label: c.node, value: d.member, mono: true },
      { label: c.project, value: d.project, mono: false },
      { label: m.created, value: formatWhen(d.created_at), mono: false, title: formatAbsolute(d.created_at) },
      { label: m.profiles, value: d.profiles.join(', ') || c.none, mono: true },
      { label: m.addresses, value: this.addresses() || UNKNOWN, mono: true },
      { label: m.processes, value: String(this.live()?.processes ?? d.state.processes ?? UNKNOWN), mono: false },
    ];
  });

  constructor() {
    const release = this.monitor.acquire();
    const events = inject(EventsService);
    const releaseEvents = events.acquire();
    effect(() => {
      const last = events.items().at(-1);
      const about = last?.kind === 'event' && last.entity === 'instances' &&
        last.name === untracked(this.name) && last.project === untracked(this.project);
      if (about || last?.kind === 'status') {
        untracked(() => this.soon());
      }
    });
    inject(DestroyRef).onDestroy(() => {
      release();
      releaseEvents();
      if (this.timer) {
        clearTimeout(this.timer);
      }
    });
  }

  /** One read for a burst of events (a restart is stop, start and an update). */
  private soon(): void {
    if (!this.detail()) {
      return;
    }
    if (this.timer) {
      clearTimeout(this.timer);
    }
    this.timer = setTimeout(() => void this.refresh(), 300);
  }

  ngOnInit(): void {
    void this.refresh(true);
  }

  protected terminalUrl(): string {
    return `/terminal/?${new URLSearchParams({ project: this.project(), name: this.name() })}`;
  }

  /** A display route opens the guest's own web client on the route's origin (ADR 0018). */
  protected protocolLabel(protocol: DisplayProtocol): string {
    return DISPLAY_PROTOCOLS[protocol];
  }

  /** The VM's graphical console (SPICE), a page of its own like the terminal. */
  protected vgaUrl(): string {
    return `/vga/?${new URLSearchParams({ project: this.project(), name: this.name() })}`;
  }

  protected async refresh(withRows = false): Promise<void> {
    try {
      const [detail, history] = await Promise.all([
        this.api.instance(this.project(), this.name()),
        this.api.instanceHistory(this.project(), this.name()),
      ]);
      this.detail.set(detail);
      this.history.set(history.actions);
      if (withRows || !this.editing()) {
        this.resetRows(detail);
      }
      if (withRows) {
        this.resetSchedule(detail);
      }
    } catch (error) {
      this.error.set(apiErrorMessage(error, t().instance.readFailed));
    }
    if (this.timer) {
      clearTimeout(this.timer);
    }
    this.timer = setTimeout(() => void this.refresh(), POLL_MS);
  }

  private resetSchedule(detail: InstanceDetail): void {
    const every = detail.config['snapshots.schedule'] ?? '';
    const preset = this.scheduleOptions().some((o) => o.value === every && o.value !== 'cron');
    this.schedule = {
      every: preset ? every : 'cron', cron: preset ? '' : every,
      expiry: detail.config['snapshots.expiry'] ?? '',
      stopped: detail.config['snapshots.schedule.stopped'] === 'true',
    };
  }

  /** The config keys the schedule form changes: what to set, what to unset. */
  private scheduleDiff(): { set: Record<string, string>; unset: string[] } {
    const config = this.detail()?.config ?? {};
    const wanted: Record<string, string> = {
      'snapshots.schedule': (this.schedule.every === 'cron' ? this.schedule.cron : this.schedule.every).trim(),
      'snapshots.expiry': this.schedule.expiry.trim(),
      'snapshots.schedule.stopped': this.schedule.stopped ? 'true' : '',
    };
    const set: Record<string, string> = {};
    const unset: string[] = [];
    for (const [key, value] of Object.entries(wanted)) {
      if (value && value !== config[key]) {
        set[key] = value;
      } else if (!value && key in config) {
        unset.push(key);
      }
    }
    return { set, unset };
  }

  protected scheduleChanges(): number {
    const { set, unset } = this.scheduleDiff();
    return Object.keys(set).length + unset.length;
  }

  protected async saveSchedule(): Promise<void> {
    const changes = this.scheduleDiff();
    await this.run('config', () => this.api.instanceConfig(this.project(), this.name(), changes), t().instance.snapshots.scheduleSaved);
  }

  protected startEditingDevices(): void {
    const d = this.detail()!;
    this.originalDevices = deviceRows(d.devices, d.own_devices.filter((n) => !FIXED_DEVICES.includes(n)));
    this.deviceRows = this.originalDevices.map((row) => ({ ...row }));
    this.editingDevices.set(true);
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
      this.error.set(set);
      return;
    }
    if (Object.keys(set).some(this.fixedDevice)) {
      this.error.set(t().instance.resources.fixedDevices);
      return;
    }
    const ok = await this.run('devices', () => this.api.instanceDevices(this.project(), this.name(), { set, unset: changes.unset }), t().instance.resources.devicesSaved);
    if (ok) {
      this.editingDevices.set(false);
    }
  }

  private resetRows(detail: InstanceDetail): void {
    this.removedKeys = [];
    this.rows.set(Object.entries(detail.config).map(([key, value]) => ({ key, value, original: value })));
  }

  private async run(action: string, call: () => Promise<{ outcome: string; message: string }>, done: string): Promise<boolean> {
    this.running.set(action);
    this.error.set('');
    try {
      const result = await call();
      if (result.outcome === 'succeeded') {
        this.toasts.show(done);
        return true;
      }
      this.error.set(result.message);
      return false;
    } catch (error) {
      this.error.set(apiErrorMessage(error, t().common.incusRefused));
      return false;
    } finally {
      this.running.set('');
      await this.refresh(true);
    }
  }

  protected async openDialog(which: 'rename' | 'move' | 'copy' | 'rebuild'): Promise<void> {
    this.menu.set(false);
    const d = this.detail()!;
    this.newName = which === 'copy' ? t().instance.dialogs.copy.defaultName(d.name) : d.name;
    this.rebuildImage = '';
    this.typedRebuild = '';
    this.dialog.set(which);
    if (which === 'move' || which === 'copy') {
      try {
        this.memberNames.set(((await this.api.members()).members ?? []).map((m) => m.name));
      } catch {
        this.memberNames.set([d.member]);
      }
      this.targetMember = which === 'move' ? (this.otherMembers()[0] ?? '') : d.member;
    }
  }

  protected dialogHeading(): string {
    const name = this.name();
    const m = t().instance.dialogs;
    return { rename: m.rename.heading(name), move: m.move.heading(name), copy: m.copy.heading(name), rebuild: m.rebuild.heading(name), '': '' }[this.dialog()];
  }

  protected dialogAction(): string {
    const busy = this.running() === this.dialog();
    const m = t().instance.dialogs;
    return {
      rename: busy ? m.rename.busy : m.rename.action, move: busy ? m.move.busy : m.move.action,
      copy: busy ? m.copy.busy : m.copy.action, rebuild: busy ? m.rebuild.busy : m.rebuild.action, '': '',
    }[this.dialog()];
  }

  /** A method, not a computed: the fields are plain ngModel properties. */
  protected dialogReady(): boolean {
    const d = this.detail();
    if (!d) {
      return false;
    }
    switch (this.dialog()) {
      case 'rename':
        return d.status === 'Stopped' && !!this.newName.trim() && this.newName.trim() !== d.name;
      case 'move':
        return d.status === 'Stopped' && !!this.targetMember;
      case 'copy':
        return !!this.newName.trim() && !!this.targetMember;
      case 'rebuild':
        return d.status === 'Stopped' && !!this.rebuildImage.trim() && this.typedRebuild === d.name;
      default:
        return false;
    }
  }

  protected async submitDialog(): Promise<void> {
    const which = this.dialog();
    const [project, name] = [this.project(), this.name()];
    const newName = this.newName.trim();
    const calls = {
      rename: () => this.api.instanceRename(project, name, newName),
      move: () => this.api.instanceMove(project, name, this.targetMember),
      copy: () => this.api.instanceCopy(project, name, newName, this.targetMember),
      rebuild: () => this.api.instanceRebuild(project, name, imageOf(this.rebuildImage.trim()), this.typedRebuild),
    };
    const m = t().instance.dialogs;
    const done = {
      rename: m.rename.done(name, newName), move: m.move.done(name, this.targetMember),
      copy: m.copy.done(newName), rebuild: m.rebuild.done(name),
    };
    if (!which) {
      return;
    }
    const ok = await this.run(which, calls[which], done[which]);
    if (ok) {
      this.dialog.set('');
      if (which === 'rename') {
        // The same page under the new name: run()'s read of the old one found nothing.
        await this.router.navigate(['/instances', project, newName]);
        this.error.set('');
        await this.refresh(true);
      }
    }
  }

  protected label(action: StateAction, idle: string): string {
    return this.running() === action ? t().instance.states[action].busy : idle;
  }

  protected state(action: StateAction): Promise<boolean> {
    return this.run(action, () => this.api.instanceState(this.project(), this.name(), action), t().instance.states[action].done(this.name()));
  }

  protected snapshot(): Promise<boolean> {
    const snapshot = this.snapshotName.trim();
    this.snapshotName = '';
    return this.run('snapshot', () => this.api.snapshotCreate(this.project(), this.name(), snapshot), t().instance.snapshots.created(snapshot));
  }

  protected async restore(): Promise<void> {
    const snapshot = this.restoring();
    const ok = await this.run('restore', () => this.api.snapshotRestore(this.project(), this.name(), snapshot, this.typedRestore), t().instance.snapshots.restored(snapshot));
    if (ok) {
      this.restoring.set('');
    }
  }

  protected backup(): Promise<boolean> {
    const backup = this.backupName.trim();
    this.backupName = '';
    return this.run('backup', () => this.api.backupCreate(this.project(), this.name(), backup, this.backupHours), t().instance.backups.created(backup));
  }

  protected deleteBackup(backup: string): Promise<boolean> {
    return this.run('backup-delete', () => this.api.backupDelete(this.project(), this.name(), backup), t().instance.backups.deleted(backup));
  }

  protected backupUrl(backup: string): string {
    return this.api.backupExportUrl(this.project(), this.name(), backup);
  }

  protected deleteSnapshot(snapshot: string): Promise<boolean> {
    return this.run('snapshot-delete', () => this.api.snapshotDelete(this.project(), this.name(), snapshot), t().instance.snapshots.deleted(snapshot));
  }

  protected async remove(): Promise<void> {
    this.running.set('delete');
    this.error.set('');
    try {
      const result = await this.api.instanceDelete(this.project(), this.name(), this.typedDelete);
      if (result.outcome === 'succeeded') {
        this.deleting.set(false);
        this.toasts.show(t().instance.deleted(this.name()));
        await this.router.navigate(['/instances']);
        return;
      }
      this.error.set(result.message);
    } catch (error) {
      this.error.set(apiErrorMessage(error, t().instance.deleteFailed));
    } finally {
      this.running.set('');
    }
  }

  protected locked(key: string): boolean {
    return LOCKED.test(key);
  }

  protected startEditing(): void {
    this.resetRows(this.detail()!);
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
    this.resetRows(this.detail()!);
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
    this.saving.set(true);
    const ok = await this.run('config', () => this.api.instanceConfig(this.project(), this.name(), { set, unset: [...this.removedKeys] }), t().instance.resources.configSaved);
    this.saving.set(false);
    if (ok) {
      this.editing.set(false);
    }
  }

  protected series(field: 'cpu' | 'memory_used' | 'rx' | 'tx'): (number | null)[] {
    return this.monitor.instanceSeries(this.key(), (i) => i[field]);
  }

  protected actionLabel(entry: InstanceHistoryEntry): string {
    const m = t().instance.activity;
    if (entry.action === 'terminal') {
      return entry.message === 'closed' ? m.terminalClosed : m.terminalOpened;
    }
    if (entry.action === 'vga') {
      return entry.message === 'closed' ? m.screenClosed : entry.outcome === 'failed' ? m.screenUnavailable : m.screenOpened;
    }
    return m.actions[entry.action] ?? entry.action;
  }

  protected bytes(value: number | null | undefined): string {
    return formatBytes(value);
  }

  protected rate(value: number | null | undefined): string {
    return value == null ? UNKNOWN : `${formatBytes(value)}/s`;
  }

  protected bitrate(value: number | null | undefined): string {
    return formatBitrate(value);
  }

  protected count(value: number | null | undefined): string {
    return value == null ? UNKNOWN : formatNumber(value, 0);
  }

  protected when(at: string | null): string {
    return formatWhen(at);
  }

  protected absolute(at: string | null): string {
    return formatAbsolute(at);
  }
}
