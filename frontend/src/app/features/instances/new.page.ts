import { ChangeDetectionStrategy, Component, DestroyRef, computed, effect, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Router, RouterLink } from '@angular/router';

import { apiErrorMessage } from '../../core/api-error';
import { ApiService } from '../../core/api.service';
import { AuthService } from '../../core/auth.service';
import { ClusterStore } from '../../core/cluster.store';
import { t } from '../../core/i18n';
import { CORRAL_UI, ToastService } from '../../shared/ui';
import { ConfigKey, HardwareGpu } from '../../core/api-types';
import { Gpu } from '../../core/generated/stack.v1';
import { AdvancedDraft, appliesTo, emptyAdvanced, incusOf, keyReachesHost, refusedKey } from './advanced';
import { describeKeys } from './config-keys';
import { DeviceRowsComponent } from './device-rows.component';
import { DESKTOP_SECRET, desktopImage, desktopIncus } from './desktop';
import { GpuChoice, InstanceDraft, gpuOf, gpuTypes, imageOf, oneServiceManifest } from './new-instance';

type Kind = 'stack' | 'standalone';

/**
 * A new instance, two ways. As a stack: the form writes a one-service manifest and opens it in
 * the editor, so it is planned, applied, owned and kept like any stack (ADR 0004). Standalone:
 * Incus creates it now, unmanaged, like `incus launch` (ADR 0017); it can be adopted later.
 */
@Component({
  selector: 'corral-new-instance',
  imports: [FormsModule, RouterLink, DeviceRowsComponent, ...CORRAL_UI],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <corral-page-header [heading]="t().instances.new.title">
      <a corralButton="ghost" routerLink="/instances">{{ t().common.cancel }}</a>
    </corral-page-header>

    <form ngNativeValidate class="flex max-w-2xl flex-col gap-4 rounded-panel border border-line bg-surface p-5" (ngSubmit)="submit()">
      <fieldset class="flex flex-col gap-2">
        <legend class="mb-1 text-small font-medium">{{ t().instances.new.management }}</legend>
        <label class="flex items-baseline gap-2 text-small">
          <input type="radio" name="kind" value="stack" [(ngModel)]="kind" />
          <span>{{ t().instances.new.asStack }}</span> <span class="text-meta text-muted">{{ t().instances.new.asStackHint }} <code>{{ draft.name || '…' }}-app</code></span>
        </label>
        <label class="flex items-baseline gap-2 text-small" [class.text-muted]="!auth.can('admin')">
          <input type="radio" name="kind" value="standalone" [(ngModel)]="kind" [disabled]="!auth.can('admin')" />
          <span>{{ t().instances.new.standalone }}</span> <span class="text-meta text-muted">{{ t().instances.new.standaloneHint }}</span>
        </label>
      </fieldset>

      <corral-field [label]="kind === 'stack' ? t().instances.new.stackName : t().instances.new.instanceName" controlId="name"
                    [hint]="t().instances.new.nameHint">
        <input corralControl id="name" name="name" class="font-mono" required autocomplete="off"
               [maxlength]="kind === 'stack' ? 30 : 63" pattern="[a-z][a-z0-9-]*" [(ngModel)]="draft.name" />
      </corral-field>

      <div class="grid gap-4 sm:grid-cols-2">
        <corral-field [label]="t().common.node" controlId="member">
          <select corralControl id="member" name="member" required [(ngModel)]="draft.member" (ngModelChange)="loadGpus($event)">
            @for (node of members(); track node) {
              <option [value]="node">{{ node }}</option>
            }
          </select>
        </corral-field>
        <corral-field [label]="t().common.project" controlId="project">
          <input corralControl id="project" name="project" class="font-mono" required [(ngModel)]="draft.project" />
        </corral-field>
      </div>

      <div class="grid gap-4 sm:grid-cols-[10rem_1fr]">
        <corral-field [label]="t().common.type" controlId="type">
          <select corralControl id="type" name="type" [(ngModel)]="draft.type" (ngModelChange)="gpu.type = typesFor().at(0) ?? 'physical'">
            <option value="container">{{ t().common.container }}</option>
            <option value="vm">{{ t().common.virtualMachine }}</option>
          </select>
        </corral-field>
        <corral-field [label]="t().common.image" controlId="image" [hint]="t().common.imageHint">
          <input corralControl id="image" name="image" class="font-mono" required list="images" [(ngModel)]="draft.image" />
          <datalist id="images">
            @for (image of images; track image) { <option [value]="image"></option> }
          </datalist>
        </corral-field>
      </div>

      <div class="grid gap-4 sm:grid-cols-3">
        <corral-field label="CPU" controlId="cpu">
          <input corralControl id="cpu" name="cpu" type="number" min="1" max="512" required [(ngModel)]="draft.cpu" />
        </corral-field>
        <corral-field [label]="t().instances.new.memory" controlId="memory" [hint]="t().common.sizeUnits">
          <input corralControl id="memory" name="memory" class="font-mono" required pattern="[1-9][0-9]*(MiB|GiB|TiB)" [(ngModel)]="draft.memory" />
        </corral-field>
        <corral-field [label]="t().instances.new.rootDisk" controlId="disk" [hint]="t().common.sizeUnits">
          <input corralControl id="disk" name="disk" class="font-mono" required pattern="[1-9][0-9]*(MiB|GiB|TiB)" [(ngModel)]="draft.disk" />
        </corral-field>
      </div>

      @if (gpus() === null) {
        <p class="text-meta text-muted">{{ t().instances.new.gpusUnreadable(draft.member) }}</p>
      } @else if (gpus()!.length) {
        <div class="grid gap-4 sm:grid-cols-[1fr_12rem]">
          <corral-field label="GPU" controlId="gpu" [hint]="t().instances.new.gpuHint">
            <select corralControl id="gpu" name="gpu" [(ngModel)]="gpu.pci" (ngModelChange)="gpu.type = typesFor().at(0) ?? 'physical'">
              <option value="">{{ t().instances.new.noGpu }}</option>
              @for (card of gpus(); track card.pci) {
                <option [value]="card.pci">{{ card.pci }} · {{ card.vendor }} {{ card.product }}{{ card.holders?.length ? t().instances.new.inUseBy(card.holders!.length) : '' }}</option>
              }
            </select>
          </corral-field>
          @if (gpu.pci) {
            <corral-field [label]="t().instances.new.mode" controlId="gpu-type">
              <select corralControl id="gpu-type" name="gpu-type" [(ngModel)]="gpu.type">
                @for (type of typesFor(); track type) { <option [value]="type">{{ type }}</option> }
              </select>
            </corral-field>
          }
        </div>
        @if (gpu.pci && gpu.type === 'mdev') {
          <corral-field [label]="t().instances.new.mdevProfile" controlId="gpu-mdev">
            <select corralControl id="gpu-mdev" name="gpu-mdev" required [(ngModel)]="gpu.mdev">
              @for (profile of profilesFor(); track profile) { <option [value]="profile">{{ profile }}</option> }
            </select>
          </corral-field>
        }
        @if (gpu.pci && gpu.type === 'mig') {
          <corral-field [label]="t().instances.new.migInstance" controlId="gpu-mig" [hint]="t().instances.new.migHint">
            <input corralControl id="gpu-mig" name="gpu-mig" class="font-mono" required pattern="MIG-[0-9a-f-]+" [(ngModel)]="gpu.mig" />
          </corral-field>
        }
      }

      @if (kind === 'stack' && draft.type === 'container') {
        <label class="flex items-baseline gap-2 text-small">
          <input type="checkbox" name="desktop" [(ngModel)]="desktop" />
          <span>{{ t().instances.new.desktop }}</span>
          <span class="text-meta text-muted">{{ t().instances.new.desktopUser }} <code>desk</code>{{ t().instances.new.desktopPassword }} <code>{{ desktopSecret }}</code></span>
        </label>
      }

      <div class="border-t border-line-soft pt-3">
        <button corralButton="ghost" size="sm" type="button" [attr.aria-expanded]="advancedOpen()" aria-controls="advanced"
                (click)="toggleAdvanced()">{{ t().instances.new.advanced }}</button>
      </div>
      @if (advancedOpen()) {
        <div id="advanced" class="flex flex-col gap-4">
          <div class="flex flex-col gap-2">
            @if (draft.type === 'container') {
              <label class="flex items-baseline gap-2 text-small">
                <input type="checkbox" name="nesting" [(ngModel)]="advanced.nesting" />
                <span>{{ t().instances.new.nesting }}</span> <span class="text-meta text-muted">{{ t().instances.new.nestingHint }}</span>
              </label>
            } @else {
              <label class="flex items-baseline gap-2 text-small">
                <input type="checkbox" name="secureboot" [(ngModel)]="advanced.secureboot" />
                <span translate="no">Secure Boot</span> <span class="text-meta text-muted">{{ t().instances.new.secureBootHint }}</span>
              </label>
            }
            <label class="flex items-baseline gap-2 text-small">
              <input type="checkbox" name="autostart" [(ngModel)]="advanced.autostart" />
              <span>{{ t().instances.new.autostart }}</span> <span class="text-meta text-muted">boot.autostart</span>
            </label>
          </div>
          <corral-field label="cloud-init user-data" controlId="user-data" [hint]="t().instances.new.userDataHint">
            <textarea corralControl id="user-data" name="userData" rows="5" class="font-mono text-small" translate="no"
                      placeholder="#cloud-config&#10;packages: [curl]" [(ngModel)]="advanced.userData"></textarea>
          </corral-field>

          <fieldset class="flex flex-col gap-1">
            <legend class="mb-1 text-small font-medium">{{ t().instances.new.moreKeys }}</legend>
            @for (row of advanced.config; track $index) {
              <div class="grid gap-2 sm:grid-cols-[16rem_1fr_auto] sm:items-start">
                <div class="flex flex-col gap-1">
                  <input corralControl class="font-mono" list="new-config-keys" [name]="'key' + $index" [attr.aria-label]="t().instances.new.key($index + 1)"
                         placeholder="limits.cpu.allowance" [(ngModel)]="row.key" />
                  @let key = row.key.trim();
                  @if (key && refused(key)) {
                    <span class="text-meta text-danger">{{ t().instances.new.keyRefused }}</span>
                  } @else if (key && about(key); as info) {
                    <span class="text-meta text-muted">{{ info.description }}</span>
                  } @else if (key && configKeys().length) {
                    <span class="text-meta text-warning">{{ t().common.keyNotDocumented }}</span>
                  }
                  @if (key && reachesHost(key)) {
                    <span class="text-meta text-warning">{{ t().common.reachesHost }}</span>
                  }
                </div>
                <input corralControl class="font-mono" [name]="'value' + $index" [attr.aria-label]="t().instances.new.value(row.key, $index + 1)" [(ngModel)]="row.value" />
                <button corralButton="ghost" size="sm" type="button" (click)="advanced.config.splice($index, 1)">{{ t().common.remove }}</button>
              </div>
            }
            <datalist id="new-config-keys">
              @for (k of keysFor(); track k.key) { <option [value]="k.key">{{ k.description }}</option> }
            </datalist>
            <div><button corralButton size="sm" type="button" (click)="advanced.config.push({ key: '', value: '' })">{{ t().common.addKey }}</button></div>
          </fieldset>

          <fieldset class="flex flex-col gap-1">
            <legend class="mb-1 text-small font-medium">{{ t().instances.new.devices }}</legend>
            <corral-device-rows [(rows)]="advanced.devices" />
          </fieldset>
        </div>
      }

      @if (kind === 'standalone') {
        <label class="flex items-center gap-2 text-small">
          <input type="checkbox" name="start" [(ngModel)]="start" /> {{ t().instances.new.startOnCreate }}
        </label>
      }

      @if (error()) {
        <corral-alert tone="danger">{{ error() }}</corral-alert>
      }

      <div class="flex gap-2">
        <button corralButton="primary" type="submit" [busy]="busy()" [disabled]="busy()">
          @if (kind === 'stack') { {{ t().instances.new.continueInEditor }} } @else { {{ busy() ? t().common.creating : t().instances.new.createInstance }} }
        </button>
      </div>
    </form>
  `,
})
export class NewInstancePage {
  private readonly api = inject(ApiService);
  private readonly router = inject(Router);
  private readonly toasts = inject(ToastService);
  private readonly store = inject(ClusterStore);
  protected readonly auth = inject(AuthService);
  protected readonly t = t;

  protected kind: Kind = 'stack';
  protected start = true;
  protected readonly busy = signal(false);
  protected readonly error = signal('');
  protected readonly images = ['images:debian/13', 'images:ubuntu/24.04', 'images:alpine/3.22', 'docker.io/library/nginx:1.27'];
  protected draft: InstanceDraft = {
    name: '', project: 'default', member: '', type: 'container',
    image: 'images:debian/13', cpu: 1, memory: '1GiB', disk: '8GiB',
  };

  protected desktop = false;
  protected readonly desktopSecret = DESKTOP_SECRET;
  protected advanced: AdvancedDraft = emptyAdvanced();
  protected readonly advancedOpen = signal(false);
  protected readonly configKeys = signal<ConfigKey[]>([]);
  private describe: (key: string) => ConfigKey | null = () => null;

  protected readonly members = computed(() => (this.store.members()?.members ?? []).map((m) => m.name));
  /** The member's GPUs; null when they could not be read. */
  protected readonly gpus = signal<HardwareGpu[] | null>([]);
  protected gpu: GpuChoice = { pci: '', type: 'physical', mdev: '', mig: '' };

  constructor() {
    inject(DestroyRef).onDestroy(this.store.acquire());
    // The image catalog opens this form with its choice (features/images).
    const chosen = history.state as { image?: string; type?: 'container' | 'vm' } | null;
    if (chosen?.image) {
      this.draft = { ...this.draft, image: chosen.image, type: chosen.type ?? 'container' };
    }
    effect(() => {
      const first = this.members()[0];
      if (first && !this.draft.member) {
        this.draft = { ...this.draft, member: first };
        void this.loadGpus(first);
      }
    });
  }

  protected async loadGpus(member: string): Promise<void> {
    this.gpu = { pci: '', type: 'physical', mdev: '', mig: '' };
    try {
      const hardware = await this.api.hardware(member);
      this.gpus.set(hardware.status === 'ok' ? (hardware.gpus ?? []) : null);
    } catch {
      this.gpus.set(null);
    }
  }

  /** Methods: the type and the card are plain fields, which no computed sees. */
  protected typesFor(): Gpu['type'][] {
    return gpuTypes(this.draft.type, this.gpus()?.find((c) => c.pci === this.gpu.pci) ?? null);
  }

  protected profilesFor(): string[] {
    return Object.keys(this.gpus()?.find((c) => c.pci === this.gpu.pci)?.mdev ?? {});
  }

  protected async toggleAdvanced(): Promise<void> {
    this.advancedOpen.update((open) => !open);
    if (this.advancedOpen() && !this.configKeys().length) {
      try {
        const keys = (await this.api.configKeys()).keys;
        this.describe = describeKeys(keys);
        this.configKeys.set(keys);
      } catch {
        this.configKeys.set([]);     // without the list, keys are still checked on create
      }
    }
  }

  /** A method: the type is a plain field, which no computed sees. */
  protected keysFor(): ConfigKey[] {
    return this.configKeys().filter((k) => appliesTo(k, this.draft.type) && !refusedKey(k.key));
  }

  protected about(key: string): ConfigKey | null {
    return this.describe(key);
  }

  protected refused(key: string): boolean {
    return refusedKey(key);
  }

  protected reachesHost(key: string): boolean {
    return keyReachesHost(key);
  }

  protected async submit(): Promise<void> {
    this.error.set('');
    const incus = incusOf(this.draft.type, this.advanced);
    if (typeof incus === 'string') {
      this.error.set(incus);
      return;
    }
    const gpu = gpuOf(this.draft.type, this.gpu);
    if (this.gpu.pci && !gpu) {
      this.error.set(t().instances.new.gpuRefused(this.draft.type === 'vm', this.gpu.type));
      return;
    }
    if (this.kind === 'stack') {
      const desktop = this.desktop && this.draft.type === 'container';
      const image = desktop ? desktopImage(this.draft.image) : this.draft.image;
      const fields = desktop ? desktopIncus(incus) : incus;
      if (image === null) {
        this.error.set(t().instances.new.desktopImage);
        return;
      }
      if (typeof fields === 'string') {
        this.error.set(fields);
        return;
      }
      await this.router.navigate(['/stacks/new'], {
        state: { manifest: oneServiceManifest({ ...this.draft, image, gpu, desktop }, fields) },
      });
      return;
    }
    this.busy.set(true);
    try {
      const d = this.draft;
      const result = await this.api.createInstance({
        project: d.project, member: d.member, name: d.name, type: d.type, image: imageOf(d.image.trim()),
        resources: { cpu: Number(d.cpu), memory: d.memory, disk: d.disk }, start: this.start,
        ...(incus ? { incus } : {}),
        ...(gpu ? { gpu } : {}),
      });
      if (result.outcome === 'failed') {
        this.error.set(result.message);
        return;
      }
      this.toasts.show(result.outcome === 'succeeded' ? t().instances.new.created(d.name) : result.message, result.outcome === 'succeeded' ? 'success' : 'info');
      this.store.refresh();
      await this.router.navigate(['/instances', d.project, d.name]);
    } catch (error) {
      this.error.set(apiErrorMessage(error, t().instances.new.createFailed));
    } finally {
      this.busy.set(false);
    }
  }
}
