import { ChangeDetectionStrategy, Component, DestroyRef, computed, inject, input, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { RouterLink } from '@angular/router';

import { apiErrorMessage } from '../../core/api-error';
import { Hardware, HardwareDisk, HardwareGpu, MemberChanges, MemberDetail, MonitorGpu } from '../../core/api-types';
import { ApiService } from '../../core/api.service';
import { AuthService } from '../../core/auth.service';
import { t } from '../../core/i18n';
import { MonitorService } from '../../core/monitor.service';
import { Draft } from '../../shared/draft';
import { UNKNOWN, formatAbsolute, formatBytes, formatNumber, formatPercent, formatUsedOf, formatWhen } from '../../shared/format';
import { CORRAL_UI, Pages, TabItem, ToastService } from '../../shared/ui';

const DISK_KIND: Partial<Record<HardwareDisk['kind'], string>> = {
  nvme: 'NVMe',
  ssd: 'SSD',
  hdd: 'HDD',
};

const SCHEDULER: MemberDetail['scheduler'][] = ['all', 'group', 'manual'];

type MemberForm = Required<MemberChanges>;

/** What the config form holds for a member. The lists are sorted, so the draft compares them. */
function formOf(m: MemberDetail): MemberForm {
  return {
    description: m.description,
    failure_domain: m.failure_domain,
    groups: [...m.groups].sort(),
    roles: m.roles.filter((r) => m.settable_roles.includes(r)).sort(),
    scheduler: m.scheduler,
  };
}

/**
 * One member: its hardware (/1.0/resources), what an admin can change (description, failure
 * domain, groups, the roles Incus lets be set, scheduling) and evacuate or restore. The database
 * roles are Incus's to assign; they show, they cannot be edited. Each GPU's sensors come live
 * from the monitor (ADR 0018, "As built: GPU sensors").
 */
@Component({
  selector: 'corral-node',
  imports: [FormsModule, RouterLink, ...CORRAL_UI],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <nav class="text-meta text-muted" [attr.aria-label]="t().nodes.detail.breadcrumb"><a routerLink="/nodes" class="text-accent hover:underline">{{ t().nodes.list.title }}</a> / <span class="font-mono">{{ name() }}</span></nav>
    @if (member(); as m) {
      <corral-page-header [heading]="m.name" [description]="m.description || m.url">
        <corral-status-pill kind="member" [status]="m.status.toLowerCase()" />
        @if (auth.can('admin')) {
          @if (m.status === 'Evacuated') {
            <button corralButton="primary" type="button" [busy]="busy() === 'restore'" [disabled]="!!busy()" (click)="restore()">
              {{ busy() === 'restore' ? t().nodes.detail.restoring : t().nodes.detail.restore }}
            </button>
          } @else {
            <button corralButton type="button" [disabled]="!!busy()" (click)="typed = ''; evacuateError.set(''); evacuating.set(true)">{{ t().nodes.detail.evacuate }}</button>
          }
        }
      </corral-page-header>

      @if (error()) {
        <corral-alert tone="danger">{{ error() }}</corral-alert>
      }

      <corral-tabs [tabs]="tabs()" [(selected)]="tab" [label]="t().nodes.detail.sections" />

      @switch (tab()) {
        @case ('hardware') {
          @if (hardware(); as h) {
            @if (h.status === 'unknown') {
              <corral-alert tone="danger" [heading]="t().nodes.hardware.noData">{{ h.reason }}</corral-alert>
            } @else {
              <div class="grid gap-4 lg:grid-cols-2">
                <section class="flex flex-col gap-3 rounded-panel border border-line bg-surface p-5" [attr.aria-label]="t().nodes.hardware.system">
                  <h2 class="text-section font-semibold">{{ t().nodes.hardware.system }}</h2>
                  <dl class="grid grid-cols-[9rem_1fr] gap-x-3 gap-y-1.5 text-small">
                    <dt class="text-muted">{{ t().nodes.hardware.machine }}</dt><dd>{{ join(h.system?.vendor, h.system?.product) }}</dd>
                    <dt class="text-muted">{{ t().nodes.hardware.motherboard }}</dt><dd>{{ h.system?.motherboard || '—' }}</dd>
                    <dt class="text-muted">{{ t().nodes.hardware.firmware }}</dt><dd>{{ h.system?.firmware || '—' }}</dd>
                    <dt class="text-muted">{{ t().common.type }}</dt><dd>{{ join(h.system?.type, h.system?.chassis) }}</dd>
                    <dt class="text-muted">{{ t().nodes.hardware.architecture }}</dt><dd class="font-mono">{{ h.cpu?.architecture || m.architecture }}</dd>
                    <dt class="text-muted">{{ t().nodes.hardware.load }}</dt><dd>{{ loadAverage(h) }}</dd>
                    <dt class="text-muted">{{ t().nodes.hardware.pciDevices }}</dt><dd>{{ h.pci_devices ?? '—' }}</dd>
                  </dl>
                </section>

                <section class="flex flex-col gap-3 rounded-panel border border-line bg-surface p-5" [attr.aria-label]="t().nodes.hardware.cpuMemory">
                  <h2 class="text-section font-semibold">{{ t().nodes.hardware.cpuMemory }}</h2>
                  @for (socket of h.cpu?.sockets ?? []; track $index) {
                    <div class="flex flex-col gap-0.5 text-small">
                      <strong class="font-medium">{{ socket.name }}</strong>
                      <span class="text-muted">{{ t().nodes.hardware.coresThreads(socket.cores, socket.threads) }} · {{ ghz(socket.frequency) }}{{ socket.frequency_turbo ? t().nodes.hardware.turbo(ghz(socket.frequency_turbo)) : '' }}</span>
                      <span class="text-meta text-muted">{{ t().nodes.hardware.cache(caches(socket.cache)) }}</span>
                    </div>
                  }
                  <div class="flex flex-col gap-0.5 text-small">
                    <strong class="font-medium">{{ t().nodes.hardware.memory }}</strong>
                    <span class="text-muted">{{ memory(h) }}</span>
                  </div>
                  @if (h.gpus?.length) {
                    <div class="flex flex-col gap-0.5 text-small">
                      <strong class="font-medium">GPU</strong>
                      @for (gpu of h.gpus; track $index) {
                        <span class="text-muted">{{ join(gpu.vendor, gpu.product) }} <code class="text-meta">{{ gpu.driver }}</code></span>
                      }
                    </div>
                  }
                </section>
              </div>

              @if (h.gpus?.length) {
                <section class="flex flex-col gap-3 rounded-panel border border-line bg-surface p-5" aria-label="GPU">
                  <h2 class="text-section font-semibold">GPU</h2>
                  <table corralTable>
                    <thead>
                      <tr>
                        <th corralTh>GPU</th><th corralTh>PCI</th><th corralTh>{{ t().nodes.hardware.driver }}</th>
                        <th corralTh>{{ t().nodes.hardware.offers }}</th><th corralTh>{{ t().nodes.hardware.usedBy }}</th>
                      </tr>
                    </thead>
                    <tbody>
                      @for (gpu of h.gpus; track gpu.pci) {
                        <tr corralTr>
                          <td corralTd>{{ join(gpu.vendor, gpu.product) }}</td>
                          <td corralTd class="font-mono">{{ gpu.pci }}</td>
                          <td corralTd class="font-mono">{{ gpu.driver || '—' }}</td>
                          <td corralTd>
                            <div class="flex flex-wrap gap-1">
                              @for (offer of offers(gpu); track offer) { <corral-badge tone="info">{{ offer }}</corral-badge> }
                            </div>
                          </td>
                          <td corralTd>
                            @if (gpu.holders === null) {
                              <corral-badge tone="warning">{{ t().nodes.hardware.unknown }}</corral-badge>
                            } @else {
                              @for (holder of gpu.holders; track holder.instance) {
                                <span class="block">
                                  <span class="font-mono">{{ holder.instance }}</span>
                                  <span class="text-meta text-muted"> {{ holder.kind === 'vm' ? t().common.vm : t().common.containerLower }} · {{ holder.type }}{{ holder.running ? '' : ' · ' + t().nodes.hardware.stopped }}</span>
                                </span>
                              } @empty { <span class="text-muted">{{ t().nodes.hardware.nobody }}</span> }
                            }
                          </td>
                        </tr>
                      }
                    </tbody>
                  </table>
                </section>

                <section class="flex flex-col gap-3 rounded-panel border border-line bg-surface p-5" [attr.aria-label]="t().nodes.gpu.live">
                  <h2 class="text-section font-semibold">{{ t().nodes.gpu.live }}</h2>
                  @for (gpu of h.gpus; track gpu.pci) {
                    @let live = liveGpu(gpu.pci);
                    <div class="flex flex-col gap-2">
                      <span class="text-small"><strong class="font-medium">{{ gpu.product || gpu.pci }}</strong> <span class="font-mono text-meta text-muted">{{ gpu.pci }}</span></span>
                      @if (live?.status === 'unknown') {
                        <corral-alert tone="warning" [heading]="t().nodes.gpu.noReadings">{{ live!.reason }}</corral-alert>
                      } @else {
                        <div class="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
                          <corral-metric-card [label]="t().nodes.gpu.temperature" [state]="gpuState(live, live?.temperature)" [value]="unit(live?.temperature, '°C')"
                                              [note]="staleNote() || (live?.fan != null ? t().nodes.gpu.fan(unit(live!.fan, 'RPM', 0)) : '')" />
                          <corral-metric-card [label]="t().nodes.gpu.power" [state]="gpuState(live, live?.power)" [value]="unit(live?.power, 'W')"
                                              [of]="live?.power_max ? t().format.of(unit(live!.power_max, 'W')) : ''"
                                              [share]="ratio(live?.power, live?.power_max)">
                            <corral-sparkline series="storage" [values]="gpuSeries(gpu.pci, 'power')" [max]="live?.power_max ?? null" [label]="t().common.last10Minutes(t().nodes.gpu.power)" />
                          </corral-metric-card>
                          <corral-metric-card [label]="t().nodes.gpu.frequency" [state]="gpuState(live, live?.frequency)" [value]="unit(live?.frequency, 'MHz', 0)"
                                              [of]="live?.frequency_max ? t().format.of(unit(live!.frequency_max, 'MHz', 0)) : ''"
                                              [share]="ratio(live?.frequency, live?.frequency_max)" />
                          <corral-metric-card [label]="t().nodes.gpu.usage" [state]="gpuState(live, live?.busy)" [value]="percent(live?.busy)"
                                              [share]="live?.busy != null ? live!.busy! / 100 : null"
                                              [note]="live?.vram_used != null ? 'VRAM ' + usedOf(live!.vram_used!, live!.vram_total) : useNote(gpu)" />
                        </div>
                      }
                    </div>
                  }
                </section>
              }

              <section class="flex flex-col gap-3 rounded-panel border border-line bg-surface p-5" [attr.aria-label]="t().nodes.disks.title">
                <h2 class="text-section font-semibold">{{ t().nodes.disks.title }}</h2>
                <table corralTable>
                  <thead>
                    <tr>
                      <th corralTh>{{ t().nodes.disks.disk }}</th><th corralTh>{{ t().nodes.disks.model }}</th><th corralTh>{{ t().common.type }}</th>
                      <th corralTh class="text-right">{{ t().common.size }}</th><th corralTh>{{ t().nodes.disks.partitions }}</th><th corralTh>{{ t().nodes.disks.pools }}</th>
                    </tr>
                  </thead>
                  <tbody>
                    @for (disk of h.disks ?? []; track disk.id) {
                      <tr corralTr>
                        <td corralTd class="font-mono">{{ disk.id }}</td>
                        <td corralTd>
                          {{ disk.model || '—' }}
                          @if (disk.serial) { <span class="block text-meta text-muted">S/N {{ disk.serial }}{{ disk.firmware ? ' · fw ' + disk.firmware : '' }}</span> }
                        </td>
                        <td corralTd>
                          <corral-badge [tone]="disk.kind === 'hdd' ? 'neutral' : 'info'">{{ kind(disk) }}</corral-badge>
                          @if (disk.read_only) { <corral-badge tone="warning">{{ t().nodes.disks.readOnly }}</corral-badge> }
                        </td>
                        <td corralTd class="text-right">{{ bytes(disk.size) }}</td>
                        <td corralTd class="text-meta">
                          @for (part of disk.partitions; track part.id) {
                            <span class="block"><code>{{ part.id }}</code> {{ bytes(part.size) }}</span>
                          } @empty { <span class="text-muted">—</span> }
                        </td>
                        <td corralTd class="font-mono text-meta">{{ pools(disk).join(', ') || '—' }}</td>
                      </tr>
                    } @empty {
                      <tr corralTr><td corralTd colspan="6" class="text-center text-muted">{{ t().nodes.disks.none }}</td></tr>
                    }
                  </tbody>
                </table>
              </section>

              <section class="flex flex-col gap-3 rounded-panel border border-line bg-surface p-5" [attr.aria-label]="t().nodes.network.label">
                <h2 class="text-section font-semibold">{{ t().nodes.network.title }}</h2>
                <table corralTable>
                  <thead><tr><th corralTh>{{ t().nodes.network.iface }}</th><th corralTh>{{ t().nodes.network.card }}</th><th corralTh>MAC</th><th corralTh>{{ t().nodes.network.link }}</th></tr></thead>
                  <tbody>
                    @for (nic of h.network ?? []; track $index) {
                      <tr corralTr>
                        <td corralTd class="font-mono">{{ nic.id || '—' }}</td>
                        <td corralTd>{{ join(nic.vendor, nic.product) }} <code class="text-meta">{{ nic.driver }}</code></td>
                        <td corralTd class="font-mono text-meta">{{ nic.address || '—' }}</td>
                        <td corralTd>
                          @if (nic.link) { {{ nic.speed ? nic.speed + ' Mb/s' : t().nodes.network.linked }}{{ nic.duplex ? ' · ' + nic.duplex : '' }} }
                          @else { <span class="text-muted">{{ t().nodes.network.noLink }}</span> }
                        </td>
                      </tr>
                    }
                  </tbody>
                </table>
                @if (h.usb?.length) {
                  <p class="text-meta text-muted">USB: {{ usb(h) }}</p>
                }
              </section>
            }
          } @else {
            <div class="corral-skeleton h-40 rounded-card bg-sunken" aria-busy="true"></div>
          }
        }

        @case ('config') {
          <form ngNativeValidate class="flex max-w-2xl flex-col gap-4 rounded-panel border border-line bg-surface p-5" (ngSubmit)="save()">
            <corral-field [label]="t().nodes.config.description" controlId="description">
              <input corralControl id="description" name="description" [(ngModel)]="draft.value.description" [disabled]="!auth.can('admin')" maxlength="255" />
            </corral-field>
            <corral-field [label]="t().nodes.config.failureDomain" controlId="failure-domain" [hint]="t().nodes.config.failureDomainHint">
              <input corralControl id="failure-domain" name="failure_domain" class="font-mono" [(ngModel)]="draft.value.failure_domain" [disabled]="!auth.can('admin')" />
            </corral-field>

            <fieldset class="flex flex-col gap-2">
              <legend class="mb-1 text-small font-medium">{{ t().nodes.config.groups }}</legend>
              @for (group of groupChoices(); track group) {
                <label class="flex items-center gap-2 text-small">
                  <input type="checkbox" [name]="'group-' + group" [ngModel]="draft.value.groups.includes(group)" (ngModelChange)="toggle(draft.value.groups, group, $event)" [disabled]="!auth.can('admin')" />
                  <span class="font-mono">{{ group }}</span>
                </label>
              }
              @if (m.available_groups === null) {
                <span class="text-meta text-muted">{{ t().nodes.config.groupsReadFailed }}</span>
              }
            </fieldset>

            <fieldset class="flex flex-col gap-2">
              <legend class="mb-1 text-small font-medium">{{ t().nodes.config.roles }}</legend>
              @for (role of databaseRoles(); track role) {
                <label class="flex items-center gap-2 text-small text-muted">
                  <input type="checkbox" checked disabled /> <span class="font-mono">{{ role }}</span> <span class="text-meta">{{ t().nodes.config.assignedByIncus }}</span>
                </label>
              }
              @for (role of m.settable_roles; track role) {
                <label class="flex items-center gap-2 text-small">
                  <input type="checkbox" [name]="'role-' + role" [ngModel]="draft.value.roles.includes(role)" (ngModelChange)="toggle(draft.value.roles, role, $event)" [disabled]="!auth.can('admin')" />
                  <span class="font-mono">{{ role }}</span>
                </label>
              }
            </fieldset>

            <fieldset class="flex flex-col gap-2">
              <legend class="mb-1 text-small font-medium">{{ t().nodes.config.newInstances }}</legend>
              @for (option of scheduler; track option) {
                <label class="flex items-baseline gap-2 text-small">
                  <input type="radio" name="scheduler" [value]="option" [(ngModel)]="draft.value.scheduler" [disabled]="!auth.can('admin')" />
                  <span>{{ t().nodes.config.scheduler[option].label }}</span> <span class="text-meta text-muted">{{ t().nodes.config.scheduler[option].hint }}</span>
                </label>
              }
            </fieldset>

            @if (auth.can('admin')) {
              <div class="flex gap-2">
                <button corralButton="primary" type="submit" [busy]="busy() === 'save'" [disabled]="!!busy() || !draft.dirty">
                  {{ busy() === 'save' ? t().common.saving : t().common.save }}
                </button>
                <button corralButton type="button" [disabled]="!draft.dirty" (click)="draft.discard()">{{ t().common.discard }}</button>
              </div>
            }
          </form>
        }

        @case ('activity') {
          <section class="rounded-panel border border-line bg-surface">
          <ol class="divide-y divide-line-soft">
            @for (entry of historyPages.items(); track $index) {
              <li class="flex items-start justify-between gap-3 px-5 py-3 text-small">
                <span>
                  <strong class="font-semibold">{{ actionLabel(entry.action) }}</strong>
                  <span class="text-muted"> {{ t().common.by(entry.principal) }} · {{ entry.outcome }}{{ entry.detail ? ' · ' + entry.detail : '' }}</span>
                  @if (entry.outcome !== 'succeeded' && entry.message) { <span class="block text-meta text-danger">{{ entry.message }}</span> }
                </span>
                <time class="shrink-0 text-meta text-muted" [attr.datetime]="entry.at" [title]="absolute(entry.at)">{{ when(entry.at) }}</time>
              </li>
            } @empty {
              <li class="px-5 py-8 text-center text-small text-muted">{{ t().nodes.activity.empty }}</li>
            }
          </ol>
          <corral-pager [pages]="historyPages" [label]="t().nodes.activity.pages" />
          </section>
        }
      }

      <corral-dialog [heading]="t().nodes.evacuate.heading(m.name)" [open]="evacuating()" [busy]="busy() === 'evacuate'" (closed)="evacuating.set(false)">
        <p class="text-small">
          {{ t().nodes.evacuate.explain(evacuateMode === 'stop') }}
          {{ t().nodes.evacuate.stacksStop }}
        </p>
        <form ngNativeValidate class="flex flex-col gap-4" (ngSubmit)="evacuate()">
          <fieldset class="flex flex-col gap-2">
            <legend class="mb-1 text-small font-medium">{{ t().nodes.evacuate.mode }}</legend>
            <label class="flex items-center gap-2 text-small"><input type="radio" name="mode" value="stop" [(ngModel)]="evacuateMode" /> {{ t().nodes.evacuate.stop }}</label>
            <label class="flex items-center gap-2 text-small"><input type="radio" name="mode" value="migrate" [(ngModel)]="evacuateMode" /> {{ t().nodes.evacuate.migrate }}</label>
            <label class="flex items-center gap-2 text-small"><input type="radio" name="mode" value="live-migrate" [(ngModel)]="evacuateMode" /> {{ t().nodes.evacuate.liveMigrate }}</label>
          </fieldset>
          <corral-field [label]="t().common.typeToConfirm(m.name)" controlId="confirm-evacuate">
            <input corralControl id="confirm-evacuate" name="confirm" class="font-mono" autocomplete="off" [(ngModel)]="typed" />
          </corral-field>
          @if (evacuateError()) {
            <corral-alert tone="danger">{{ evacuateError() }}</corral-alert>
          }
          <div class="flex justify-end gap-2">
            <button corralButton type="button" [disabled]="busy() === 'evacuate'" (click)="evacuating.set(false)">{{ t().common.cancel }}</button>
            <button corralButton="danger" type="submit" [busy]="busy() === 'evacuate'" [disabled]="typed !== m.name || !!busy()">
              {{ busy() === 'evacuate' ? t().nodes.evacuate.evacuating : t().nodes.evacuate.submit }}
            </button>
          </div>
        </form>
      </corral-dialog>
    } @else if (error()) {
      <corral-alert tone="danger">{{ error() }}</corral-alert>
    } @else {
      <div class="corral-skeleton h-24 rounded-card bg-sunken" aria-busy="true"></div>
    }
  `,
})
export class NodePage {
  private readonly api = inject(ApiService);
  private readonly toasts = inject(ToastService);
  protected readonly auth = inject(AuthService);

  /** From the route. */
  readonly name = input.required<string>();

  private readonly monitor = inject(MonitorService);
  protected readonly member = signal<MemberDetail | null>(null);
  protected readonly historyPages = new Pages(computed(() => this.member()?.history ?? []));
  protected readonly hardware = signal<Hardware | null>(null);
  protected readonly error = signal('');
  protected readonly busy = signal('');
  protected readonly evacuating = signal(false);
  protected readonly evacuateError = signal('');
  protected readonly tab = signal('hardware');
  protected readonly scheduler = SCHEDULER;
  protected readonly t = t;
  protected typed = '';
  protected evacuateMode = 'stop';
  /** The config form. It follows the member until something is typed, and resets after its own save. */
  protected readonly draft = new Draft<MemberForm>({ description: '', failure_domain: '', groups: [], roles: [], scheduler: 'all' });

  protected readonly tabs = computed<TabItem[]>(() => [
    { id: 'hardware', label: t().nodes.detail.hardware },
    { id: 'config', label: t().nodes.detail.config },
    { id: 'activity', label: t().nodes.detail.activity, count: this.member()?.history.length ?? null },
  ]);

  protected readonly databaseRoles = computed(() => {
    const m = this.member();
    return m ? m.roles.filter((r) => !m.settable_roles.includes(r)) : [];
  });

  protected readonly groupChoices = computed(() => {
    const m = this.member();
    return [...new Set([...(m?.available_groups ?? []), ...(m?.groups ?? [])])].sort();
  });

  constructor() {
    inject(DestroyRef).onDestroy(this.monitor.acquire());
  }

  ngOnInit(): void {
    void this.load();
    this.api
      .hardware(this.name())
      .then((h) => this.hardware.set(h))
      .catch((e) => this.hardware.set({ status: 'unknown', reason: apiErrorMessage(e, t().nodes.detail.readFailedShort) }));
  }

  private async load(): Promise<void> {
    try {
      const m = await this.api.member(this.name());
      this.member.set(m);
      this.draft.read(formOf(m));
    } catch (error) {
      this.error.set(apiErrorMessage(error, t().nodes.detail.readFailed));
    }
  }

  protected toggle(list: string[], value: string, on: boolean): void {
    const at = list.indexOf(value);
    if (on && at < 0) {
      list.push(value);
      list.sort();
    } else if (!on && at >= 0) {
      list.splice(at, 1);
    }
  }

  protected async save(): Promise<void> {
    this.busy.set('save');
    this.error.set('');
    try {
      await this.api.updateMember(this.name(), this.draft.value);
      this.draft.saved();
      this.toasts.show(t().nodes.detail.updated(this.name()), 'success');
      await this.load();
    } catch (error) {
      this.error.set(apiErrorMessage(error, t().nodes.detail.saveFailed));
    } finally {
      this.busy.set('');
    }
  }

  /** A refusal stays in the dialog, with the mode chosen and the name typed. */
  protected async evacuate(): Promise<void> {
    if (await this.changeState('evacuate', { mode: this.evacuateMode, confirm: this.typed }, this.evacuateError)) {
      this.evacuating.set(false);
    }
  }

  protected async restore(): Promise<void> {
    await this.changeState('restore');
  }

  private async changeState(
    action: 'evacuate' | 'restore', options: { mode?: string; confirm?: string } = {}, error = this.error,
  ): Promise<boolean> {
    this.busy.set(action);
    error.set('');
    let done = false;
    try {
      const result = await this.api.memberState(this.name(), action, options);
      done = result.outcome === 'succeeded';
      if (done) {
        this.toasts.show(result.message, 'success');
      } else {
        error.set(result.message);
      }
    } catch (failure) {
      error.set(apiErrorMessage(failure, action === 'evacuate' ? t().nodes.detail.evacuateFailed : t().nodes.detail.restoreFailed));
    } finally {
      // Busy through the read, so the dialog's button cannot send it twice.
      await this.load();
      this.busy.set('');
    }
    return done;
  }

  protected kind(disk: HardwareDisk): string {
    return disk.kind === 'removable' ? t().nodes.disks.removable : (DISK_KIND[disk.kind] ?? disk.kind);
  }

  protected pools(disk: HardwareDisk): string[] {
    return [...disk.pools, ...disk.partitions.flatMap((p) => p.pools)];
  }

  protected liveGpu(pci: string | null): MonitorGpu | null {
    return this.monitor.latest()?.members[this.name()]?.gpus?.find((g) => g.pci === pci) ?? null;
  }

  protected gpuSeries(pci: string | null, figure: 'power' | 'temperature'): (number | null)[] {
    return this.monitor.samples().map((s) => s.members[this.name()]?.gpus?.find((g) => g.pci === pci)?.[figure] ?? null);
  }

  /** `stale`: the last sample is too old to stand for now, so the card greys. */
  protected gpuState(live: MonitorGpu | null, value: number | null | undefined) {
    if (!this.monitor.latest()) return 'loading' as const;
    if (!live || value == null) return 'nodata' as const;
    return this.monitor.stale() ? ('stale' as const) : ('ok' as const);
  }

  protected staleNote(): string {
    return this.monitor.stale() ? t().common.lastReading(formatWhen(this.monitor.sampleAt())) : '';
  }

  protected unit(value: number | null | undefined, unit: string, digits?: number): string {
    return value == null ? UNKNOWN : `${formatNumber(value, digits)} ${unit}`;
  }

  protected ratio(value: number | null | undefined, of: number | null | undefined): number | null {
    return value != null && of ? Math.min(value / of, 1) : null;
  }

  protected percent(value: number | null | undefined): string {
    return formatPercent(value);
  }

  protected usedOf(used: number, total: number | null): string {
    const figure = formatUsedOf(used, total);
    return `${figure.value} ${figure.of}`.trim();
  }

  protected useNote(gpu: HardwareGpu): string {
    return gpu.driver === 'nvidia'
      ? t().nodes.gpu.nvidiaNoSensors
      : t().nodes.gpu.noUsage(gpu.driver || UNKNOWN);
  }

  /** The GPU types this card can be given as (ADR 0018). Containers can always share it. */
  protected offers(gpu: HardwareGpu): string[] {
    const offers = ['physical'];
    if (gpu.render) offers.push('native-context');
    if (gpu.sriov?.enabled) offers.push(`sriov ${gpu.sriov.enabled}/${gpu.sriov.maximum}`);
    for (const [name, profile] of Object.entries(gpu.mdev)) offers.push(`mdev ${name} (${profile.available})`);
    return offers;
  }

  protected join(...parts: (string | null | undefined)[]): string {
    return parts.filter(Boolean).join(' · ') || '—';
  }

  protected ghz(mhz: number | null): string {
    return mhz ? `${formatNumber(mhz / 1000, 2)} GHz` : '—';
  }

  protected caches(cache: { level: number; type: string; size: number }[]): string {
    return cache.map((c) => `L${c.level}${c.type === 'Unified' ? '' : c.type[0].toLowerCase()} ${formatBytes(c.size)}`).join(' · ') || '—';
  }

  protected memory(h: Hardware): string {
    const u = formatUsedOf(h.memory?.used ?? null, h.memory?.total ?? null);
    return t().nodes.hardware.memoryInUse(u.value, u.of);
  }

  protected loadAverage(h: Hardware): string {
    const l = h.load;
    if (!l || l['1m'] == null) {
      return '—';
    }
    return `${[l['1m'], l['5m'], l['15m']].map((v) => (v == null ? '—' : formatNumber(v, 2))).join(' / ')} · ${t().nodes.hardware.processes(l.processes ?? '—')}`;
  }

  protected usb(h: Hardware): string {
    return (h.usb ?? []).map((u) => u.product || u.vendor || '?').join(', ');
  }

  protected bytes(value: number | null): string {
    return formatBytes(value);
  }

  protected actionLabel(action: string): string {
    return t().nodes.activity.actions[action] ?? action;
  }

  protected when(at: string): string {
    return formatWhen(at);
  }

  protected absolute(at: string): string {
    return formatAbsolute(at);
  }
}
