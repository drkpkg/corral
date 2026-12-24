import { ChangeDetectionStrategy, Component, WritableSignal, computed, effect, inject, signal, viewChild } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { RouterLink } from '@angular/router';

import { apiErrorMessage } from '../../core/api-error';
import { CachedImage, ImageActionResult, ImagesView, RemoteImage } from '../../core/api-types';
import { ApiService } from '../../core/api.service';
import { AuthService } from '../../core/auth.service';
import { t } from '../../core/i18n';
import { UNKNOWN, formatAbsolute, formatBytes, formatWhen } from '../../shared/format';
import { CORRAL_UI, Pages, TabItem, ToastService } from '../../shared/ui';
import { imageOf } from '../instances/new-instance';
import { ImageKind, offeredTypes, reference } from './catalog';
import { ImageCatalogComponent } from './catalog.component';

/**
 * The images of every project: what Incus downloaded to create instances, and what an admin
 * pulled ahead of a create. No instance depends on its image, so deleting one only frees the pool.
 * The remote catalog is the other tab: what can be pulled.
 */
@Component({
  selector: 'corral-images',
  imports: [FormsModule, RouterLink, ImageCatalogComponent, ...CORRAL_UI],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <corral-page-header [heading]="t().images.title" [tip]="t().images.tip" [description]="summary()">
      @if (tab() === 'cluster') {
        <button corralButton type="button" (click)="load()" [busy]="loading()">{{ loading() ? t().common.refreshing : t().common.refresh }}</button>
      }
      @if (auth.can('admin')) {
        <button corralButton="primary" type="button" (click)="openPull()">{{ t().images.pullOpen }}</button>
      }
    </corral-page-header>
    @if (error()) {
      <corral-alert tone="danger">
        <span>{{ error() }}</span>
        <button corralButton size="sm" type="button" class="ml-auto" (click)="error.set('')">{{ t().common.close }}</button>
      </corral-alert>
    }

    <corral-tabs [tabs]="tabs()" [(selected)]="tab" [label]="t().images.tabs" />

    <!-- The catalog stays mounted once opened, so going back to it keeps the search. -->
    @if (catalogOpened()) {
      <div [class.hidden]="tab() !== 'catalog'">
        <corral-image-catalog class="flex flex-col gap-5" (pull)="openPull($event.image, $event.type)" />
      </div>
    }

    @if (tab() === 'cluster') {
      <section class="overflow-hidden rounded-panel border border-line bg-surface" [attr.aria-label]="t().images.inCluster">
        @if (images()?.status === 'unknown') {
          <p class="px-5 py-4 text-small text-unknown">{{ t().common.noDataReason(images()?.reason ?? '') }}</p>
        }
        <div class="overflow-x-auto">
          <table corralTable>
            <thead>
              <tr corralTr>
                <th corralTh>{{ t().common.image }}</th><th corralTh>{{ t().common.type }}</th><th corralTh>{{ t().common.project }}</th>
                <th corralTh class="text-right">{{ t().common.size }}</th><th corralTh>{{ t().images.lastUsed }}</th><th corralTh>{{ t().images.instancesMade }}</th>
                @if (auth.can('admin')) { <th corralTh><span class="sr-only">{{ t().images.actions }}</span></th> }
              </tr>
            </thead>
            <tbody>
              @for (image of pages.items(); track image.project + image.fingerprint) {
                <tr corralTr>
                  <td corralTd>
                    <span class="flex flex-col">
                      <span class="flex items-center gap-2 font-medium">
                        {{ image.description ?? dash }}
                        @if (!image.cached) { <corral-badge tone="accent">{{ t().images.pulledBadge }}</corral-badge> }
                      </span>
                      <span class="font-mono text-meta text-muted" [title]="image.fingerprint">{{ image.fingerprint.slice(0, 12) }}{{ image.source ? ' · ' + image.source : '' }}</span>
                    </span>
                  </td>
                  <td corralTd>{{ image.type === 'virtual-machine' ? t().common.vm : t().common.container }}</td>
                  <td corralTd>{{ image.project }}</td>
                  <td corralTd class="text-right">{{ bytes(image.size) }}</td>
                  <td corralTd><time [attr.datetime]="image.last_used_at" [title]="absolute(image.last_used_at)">{{ when(image.last_used_at) }}</time></td>
                  <td corralTd>
                    @for (name of image.made_from; track name) {
                      <a [routerLink]="['/instances', image.project, name]" class="mr-2 font-mono text-accent hover:underline">{{ name }}</a>
                    } @empty { <span class="text-muted">{{ t().images.none }}</span> }
                  </td>
                  @if (auth.can('admin')) {
                    <td corralTd class="text-right">
                      <button corralButton="ghost" size="sm" type="button" (click)="askDelete(image)">{{ t().common.deleteEllipsis }}</button>
                    </td>
                  }
                </tr>
              } @empty {
                <tr corralTr>
                  <td corralTd colspan="7" class="py-8 text-center text-muted">
                    @if (images()) {
                      <span class="flex flex-col items-center gap-3">
                        {{ t().images.empty }}
                        <button corralButton size="sm" type="button" (click)="tab.set('catalog')">{{ t().images.catalog }}</button>
                      </span>
                    } @else { {{ t().common.loading }} }
                  </td>
                </tr>
              }
            </tbody>
          </table>
        </div>
        <corral-pager [pages]="pages" [label]="t().images.pages" />
      </section>
    }

    <corral-dialog [heading]="t().images.pullHeading" [open]="pullOpen()" [busy]="pulling()" (closed)="pullOpen.set(false)">
      <p class="text-small text-muted">{{ t().images.pullTip }}</p>
      <form ngNativeValidate class="flex flex-col gap-4" (ngSubmit)="pull()">
        @if (pullImage(); as image) {
          <!-- From the catalog: the reference is the product's, only the type and the project are chosen. -->
          <div class="flex flex-col gap-0.5 rounded-card border border-line-soft bg-sunken px-4 py-3">
            <span class="font-medium">{{ image.os }} {{ image.release_title ?? image.release }}</span>
            <span class="font-mono text-small text-muted">{{ pullReference }} · {{ image.architecture }}</span>
          </div>
          <fieldset class="flex flex-col gap-2">
            <legend class="mb-1 text-small font-medium">{{ t().common.type }}</legend>
            @for (kind of pullTypes; track kind) {
              <label class="flex items-baseline gap-2 text-small">
                <input type="radio" name="type" [value]="kind" [(ngModel)]="pullType" />
                <span>{{ kind === 'vm' ? t().common.virtualMachine : t().common.container }}</span>
                <span class="text-meta text-muted">{{ bytes(kind === 'vm' ? image.vm_size : image.container_size) }}</span>
              </label>
            }
          </fieldset>
        } @else {
          <corral-field [label]="t().common.image" controlId="pull-image" [hint]="t().common.imageHint">
            <input corralControl id="pull-image" name="image" class="font-mono" required autocomplete="off" [(ngModel)]="pullReference" />
          </corral-field>
          <p class="-mt-2 text-meta text-muted">
            {{ t().images.orCatalog }} <button type="button" class="font-medium text-accent hover:underline" (click)="toCatalog()">{{ t().images.catalogLink }}</button>.
          </p>
          <corral-field [label]="t().common.type" controlId="pull-type">
            <select corralControl id="pull-type" name="type" [(ngModel)]="pullType">
              <option value="container">{{ t().common.container }}</option>
              <option value="vm">{{ t().common.virtualMachine }}</option>
            </select>
          </corral-field>
        }
        <corral-field [label]="t().common.project" controlId="pull-project">
          <input corralControl id="pull-project" name="project" class="font-mono" required [(ngModel)]="pullProject" />
        </corral-field>
        @if (pullError()) {
          <corral-alert tone="danger">{{ pullError() }}</corral-alert>
        }
        <div class="flex justify-end gap-2">
          <button corralButton type="button" [disabled]="pulling()" (click)="pullOpen.set(false)">{{ t().common.cancel }}</button>
          <button corralButton="primary" type="submit" [busy]="pulling()" [disabled]="pulling() || !pullReference || !pullProject">
            {{ pulling() ? t().images.pulling : t().common.download }}
          </button>
        </div>
      </form>
    </corral-dialog>

    <corral-dialog [heading]="t().images.deleteHeading(deleting()?.description ?? '')" [open]="!!deleting()" [busy]="busy()" (closed)="deleting.set(null)">
      @if (deleting(); as image) {
        <p class="text-small">
          {{ t().images.deleteExplain(bytes(image.size), image.made_from.length > 0) }}
        </p>
        @if (deleteError()) {
          <corral-alert tone="danger">{{ deleteError() }}</corral-alert>
        }
        <div class="flex justify-end gap-2">
          <button corralButton type="button" [disabled]="busy()" (click)="deleting.set(null)">{{ t().common.cancel }}</button>
          <button corralButton="danger" type="button" [busy]="busy()" [disabled]="busy()" (click)="deleteImage(image)">
            {{ busy() ? t().common.deleting : t().images.deleteImage }}
          </button>
        </div>
      }
    </corral-dialog>
  `,
})
export class ImagesPage {
  private readonly api = inject(ApiService);
  private readonly toasts = inject(ToastService);
  protected readonly auth = inject(AuthService);
  protected readonly dash = UNKNOWN;
  protected readonly t = t;
  private readonly catalog = viewChild(ImageCatalogComponent);

  protected readonly images = signal<ImagesView | null>(null);
  protected readonly pages = new Pages(computed(() => this.images()?.images ?? []));
  protected readonly tab = signal('cluster');
  protected readonly catalogOpened = signal(false);
  protected readonly tabs = computed<TabItem[]>(() => [
    { id: 'cluster', label: t().images.inCluster, count: this.images()?.status === 'ok' ? this.images()!.images.length : null },
    { id: 'catalog', label: t().images.catalog },
  ]);
  protected readonly summary = computed(() => {
    const view = this.images();
    if (view?.status !== 'ok' || !view.images.length) {
      return '';
    }
    const size = view.images.reduce((sum, i) => sum + (i.size ?? 0), 0);
    return t().images.summary(view.images.length, formatBytes(size), view.images.filter((i) => !i.cached).length);
  });
  protected readonly loading = signal(false);
  protected readonly busy = signal(false);
  protected readonly pulling = signal(false);
  /** A failed read. A refused pull or delete shows inside its own dialog. */
  protected readonly error = signal('');
  protected readonly pullError = signal('');
  protected readonly deleteError = signal('');
  protected readonly deleting = signal<CachedImage | null>(null);

  protected readonly pullOpen = signal(false);
  protected pullReference = '';
  protected pullType: ImageKind = 'container';
  protected pullProject = 'default';
  /** A catalog product, with the types it offers; null for a reference typed by hand. */
  protected readonly pullImage = signal<RemoteImage | null>(null);
  protected pullTypes: ImageKind[] = [];

  constructor() {
    void this.load();
    effect(() => {
      if (this.tab() === 'catalog') {
        this.catalogOpened.set(true);
      }
    });
  }

  protected async load(): Promise<void> {
    this.loading.set(true);
    this.error.set('');
    try {
      this.images.set(await this.api.images());
    } catch (error) {
      this.error.set(apiErrorMessage(error, t().images.readFailed));
    } finally {
      this.loading.set(false);
    }
  }

  protected openPull(image?: RemoteImage, type?: ImageKind): void {
    this.pullImage.set(image ?? null);
    this.pullTypes = image ? offeredTypes(image) : [];
    this.pullReference = image ? reference(image) : '';
    this.pullType = type ?? this.pullTypes[0] ?? 'container';
    this.pullError.set('');
    this.pullOpen.set(true);
  }

  protected toCatalog(): void {
    this.pullOpen.set(false);
    this.tab.set('catalog');
  }

  /** A refusal stays in the dialog with what was typed; the dialog closes when Incus took it. */
  protected async pull(): Promise<void> {
    this.pulling.set(true);
    this.pullError.set('');
    let done = false;
    try {
      const reference = this.pullReference.trim();
      done = this.report(await this.api.pullImage(this.pullProject, imageOf(reference), this.pullType), t().images.pulled(reference), this.pullError);
    } catch (error) {
      this.pullError.set(apiErrorMessage(error, t().images.pullFailed));
    } finally {
      this.pulling.set(false);
    }
    if (done) {
      this.pullOpen.set(false);
      await Promise.all([this.load(), this.catalog()?.load()]);
    }
  }

  protected askDelete(image: CachedImage): void {
    this.deleteError.set('');
    this.deleting.set(image);
  }

  protected async deleteImage(image: CachedImage): Promise<void> {
    this.busy.set(true);
    this.deleteError.set('');
    let done = false;
    try {
      done = this.report(await this.api.deleteImage(image.project, image.fingerprint),
                         t().images.deleted(image.description ?? image.fingerprint.slice(0, 12)), this.deleteError);
    } catch (error) {
      this.deleteError.set(apiErrorMessage(error, t().images.deleteFailed));
    } finally {
      this.busy.set(false);
    }
    if (done) {
      this.deleting.set(null);
      await Promise.all([this.load(), this.catalog()?.load()]);
    }
  }

  /** False when Incus refused. `unknown` is Incus still working past the wait: its own message says so. */
  private report(result: ImageActionResult, succeeded: string, error: WritableSignal<string>): boolean {
    if (result.outcome === 'failed') {
      error.set(result.message);
      return false;
    }
    this.toasts.show(result.outcome === 'succeeded' ? succeeded : result.message);
    return true;
  }

  protected when(at: string | null): string {
    return formatWhen(at);
  }

  protected absolute(at: string | null): string {
    return formatAbsolute(at);
  }

  protected bytes(value: number | null | undefined): string {
    return formatBytes(value);
  }
}
