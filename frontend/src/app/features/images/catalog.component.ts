import { ChangeDetectionStrategy, Component, computed, inject, output, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Router } from '@angular/router';

import { apiErrorMessage } from '../../core/api-error';
import { RemoteImage, RemoteImagesView } from '../../core/api-types';
import { ApiService } from '../../core/api.service';
import { AuthService } from '../../core/auth.service';
import { t } from '../../core/i18n';
import { formatAbsolute, formatBytes, formatWhen } from '../../shared/format';
import { CORRAL_UI, Pages } from '../../shared/ui';
import { CatalogFilter, ImageKind, NO_FILTER, distributions, filterCatalog, offeredTypes, pullable, reference, valuesOf } from './catalog';

/**
 * What images.linuxcontainers.org offers, as the backend last read it (kept an hour): searched
 * by name and narrowed by distribution, variant, type and architecture. Each product is pulled
 * into a project, or opens the new-instance form with its reference.
 */
@Component({
  selector: 'corral-image-catalog',
  imports: [FormsModule, ...CORRAL_UI],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    @if (error()) {
      <corral-alert tone="danger">{{ error() }}</corral-alert>
    }
    <section class="overflow-hidden rounded-panel border border-line bg-surface" [attr.aria-label]="t().images.catalog">
      <div class="flex flex-wrap items-end gap-3 border-b border-line-soft px-5 py-4">
        <corral-field class="min-w-56 flex-1" [label]="t().images.search" controlId="catalog-search">
          <input corralControl id="catalog-search" name="search" type="search" autocomplete="off" [placeholder]="t().images.searchPlaceholder"
                 [ngModel]="filter().text" (ngModelChange)="set('text', $event)" />
        </corral-field>
        <corral-field class="lg:hidden" [label]="t().images.distribution" controlId="catalog-os">
          <select corralControl id="catalog-os" name="os" [ngModel]="filter().os" (ngModelChange)="set('os', $event)">
            <option value="">{{ t().images.all }}</option>
            @for (d of distributions(); track d.os) { <option [value]="d.os">{{ d.os }} ({{ d.count }})</option> }
          </select>
        </corral-field>
        <corral-field [label]="t().images.variant" controlId="catalog-variant">
          <select corralControl id="catalog-variant" name="variant" [ngModel]="filter().variant" (ngModelChange)="set('variant', $event)">
            <option value="">{{ t().images.all }}</option>
            @for (v of variants(); track v) { <option [value]="v">{{ v }}</option> }
          </select>
        </corral-field>
        <corral-field [label]="t().common.type" controlId="catalog-type">
          <select corralControl id="catalog-type" name="type" [ngModel]="filter().type" (ngModelChange)="set('type', $event)">
            <option value="">{{ t().images.anyType }}</option>
            <option value="container">{{ t().common.container }}</option>
            <option value="vm">{{ t().common.virtualMachine }}</option>
          </select>
        </corral-field>
        <corral-field [label]="t().images.architecture" controlId="catalog-arch">
          <select corralControl id="catalog-arch" name="architecture" [ngModel]="filter().architecture" (ngModelChange)="set('architecture', $event)">
            <option value="">{{ t().images.all }}</option>
            @for (a of architectures(); track a) {
              <option [value]="a">{{ view()?.architectures?.includes(a) ? t().images.ofCluster(a) : a }}</option>
            }
          </select>
        </corral-field>
      </div>

      <div class="flex flex-wrap items-center gap-x-3 gap-y-1 border-b border-line-soft px-5 py-2 text-meta text-muted">
        <span class="font-medium text-ink-soft">{{ t().images.results(shown().length) }}</span>
        @if (view(); as v) {
          <span class="font-mono">{{ v.server }}</span>
          @if (v.fetched_at) { <time [attr.datetime]="v.fetched_at" [title]="absolute(v.fetched_at)">{{ t().images.readAt(when(v.fetched_at)) }}</time> }
        }
        @if (filtered()) {
          <button corralButton="ghost" size="sm" type="button" (click)="filter.set(defaults())">{{ t().images.clearFilters }}</button>
        }
        <button corralButton="ghost" size="sm" type="button" class="ml-auto" [busy]="loading()" [disabled]="loading()" (click)="load(true)">
          {{ loading() ? t().common.loading : t().images.reread }}
        </button>
      </div>
      @if (view()?.status === 'unknown') {
        <p class="border-b border-line-soft px-5 py-3 text-small text-unknown">{{ t().common.noDataReason(view()?.reason ?? '') }}</p>
      } @else if (view()?.images?.length && view()!.architectures === null) {
        <p class="border-b border-line-soft px-5 py-3 text-small text-unknown">{{ t().images.localUnknown }}</p>
      }

      <div class="lg:grid lg:grid-cols-[13rem_minmax(0,1fr)]">
        <nav class="max-lg:hidden border-r border-line-soft py-2" [attr.aria-label]="t().images.distribution">
          <button type="button" class="flex w-full items-center justify-between gap-2 px-5 py-1.5 text-left text-small hover:bg-sunken"
                  [attr.aria-pressed]="!filter().os" [class.bg-accent-soft]="!filter().os" [class.text-accent-strong]="!filter().os" (click)="set('os', '')">
            <span>{{ t().images.all }}</span><span class="text-meta text-muted">{{ allCount() }}</span>
          </button>
          @for (d of distributions(); track d.os) {
            <button type="button" class="flex w-full items-center justify-between gap-2 px-5 py-1.5 text-left text-small hover:bg-sunken"
                    [attr.aria-pressed]="filter().os === d.os" [class.bg-accent-soft]="filter().os === d.os"
                    [class.text-accent-strong]="filter().os === d.os" (click)="set('os', d.os)">
              <span class="truncate">{{ d.os }}</span><span class="text-meta text-muted">{{ d.count }}</span>
            </button>
          }
        </nav>

        <div class="min-w-0">
          <div class="overflow-x-auto">
            <table corralTable>
              <thead>
                <tr corralTr>
                  <th corralTh>{{ t().common.image }}</th><th corralTh>{{ t().images.variant }}</th><th corralTh>{{ t().images.architecture }}</th>
                  <th corralTh class="text-right">{{ t().common.container }}</th><th corralTh class="text-right">{{ t().common.vm }}</th>
                  <th corralTh>{{ t().images.built }}</th><th corralTh><span class="sr-only">{{ t().images.actions }}</span></th>
                </tr>
              </thead>
              <tbody>
                @for (image of pages.items(); track image.alias + image.architecture) {
                  <tr corralTr>
                    <td corralTd>
                      <span class="flex flex-col">
                        <span class="flex items-center gap-2 font-medium">
                          {{ image.os }} {{ image.release_title ?? image.release }}
                          @if (image.local?.length) {
                            <corral-badge tone="success" [corralTooltip]="cachedIn(image)">{{ t().images.cachedBadge }}</corral-badge>
                          }
                        </span>
                        <span class="font-mono text-meta text-muted">{{ ref(image) }}</span>
                      </span>
                    </td>
                    <td corralTd class="font-mono">{{ image.variant }}</td>
                    <td corralTd class="font-mono">{{ image.architecture }}</td>
                    <td corralTd class="text-right">
                      @if (image.container_size != null) { {{ bytes(image.container_size) }} } @else { <span class="text-faint">{{ t().images.notOffered }}</span> }
                    </td>
                    <td corralTd class="text-right">
                      @if (image.vm_size != null) { {{ bytes(image.vm_size) }} } @else { <span class="text-faint">{{ t().images.notOffered }}</span> }
                    </td>
                    <td corralTd><time [attr.datetime]="image.built_at" [title]="absolute(image.built_at)">{{ when(image.built_at) }}</time></td>
                    <td corralTd class="text-right whitespace-nowrap">
                      @if (canPull(image)) {
                        @if (auth.can('operator')) {
                          <button corralButton="ghost" size="sm" type="button" (click)="create(image)">{{ t().images.newInstance }}</button>
                        }
                        @if (auth.can('admin')) {
                          <button corralButton size="sm" type="button" (click)="pull.emit({ image, type: typeFor(image) })">{{ t().images.pullEllipsis }}</button>
                        }
                      } @else {
                        <span class="text-meta text-muted" [corralTooltip]="t().images.otherArchitecture(image.architecture ?? '')">{{ t().images.otherArchitectureShort }}</span>
                      }
                    </td>
                  </tr>
                } @empty {
                  <tr corralTr>
                    <td corralTd colspan="7" class="py-8 text-center text-muted">
                      {{ view() ? (view()!.images.length ? t().images.noMatch : t().images.empty) : t().common.loading }}
                    </td>
                  </tr>
                }
              </tbody>
            </table>
          </div>
          <corral-pager [pages]="pages" [label]="t().images.pages" />
        </div>
      </div>
    </section>
  `,
})
export class ImageCatalogComponent {
  private readonly api = inject(ApiService);
  private readonly router = inject(Router);
  protected readonly auth = inject(AuthService);
  protected readonly t = t;

  readonly pull = output<{ image: RemoteImage; type: ImageKind }>();

  protected readonly view = signal<RemoteImagesView | null>(null);
  protected readonly loading = signal(false);
  protected readonly error = signal('');
  /** What "clear" goes back to: a one-architecture cluster's own architecture, nothing else. */
  protected readonly defaults = signal<CatalogFilter>(NO_FILTER);
  protected readonly filter = signal<CatalogFilter>(NO_FILTER);

  private readonly images = computed(() => this.view()?.images ?? []);
  protected readonly shown = computed(() => filterCatalog(this.images(), this.filter()));
  protected readonly pages = new Pages(this.shown, 15);
  protected readonly distributions = computed(() => distributions(this.images(), this.filter()));
  protected readonly allCount = computed(() => filterCatalog(this.images(), this.filter(), 'os').length);
  protected readonly variants = computed(() => valuesOf(this.images(), 'variant'));
  protected readonly architectures = computed(() => valuesOf(this.images(), 'architecture'));
  protected readonly filtered = computed(() => JSON.stringify(this.filter()) !== JSON.stringify(this.defaults()));

  constructor() {
    void this.load();
  }

  async load(refresh = false): Promise<void> {
    this.loading.set(true);
    this.error.set('');
    try {
      const first = this.view() === null;
      const view = await this.api.remoteImages(refresh);
      this.view.set(view);
      // A one-architecture cluster sees its own images first; every other one stays a filter away.
      if (first && view.architectures?.length === 1) {
        this.defaults.set({ ...NO_FILTER, architecture: view.architectures[0] });
        this.filter.set(this.defaults());
      }
    } catch (error) {
      this.error.set(apiErrorMessage(error, t().images.catalogFailed));
    } finally {
      this.loading.set(false);
    }
  }

  protected set<K extends keyof CatalogFilter>(key: K, value: CatalogFilter[K]): void {
    this.filter.update((f) => ({ ...f, [key]: value }));
    this.pages.go(0);
  }

  protected async create(image: RemoteImage): Promise<void> {
    await this.router.navigate(['/instances/new'], { state: { image: reference(image), type: this.typeFor(image) } });
  }

  /** The type the filter asks for when the product has it, else the first it offers. */
  protected typeFor(image: RemoteImage): ImageKind {
    const types = offeredTypes(image);
    const wanted = this.filter().type;
    return wanted && types.includes(wanted) ? wanted : types[0];
  }

  protected canPull(image: RemoteImage): boolean {
    return pullable(image, this.view()?.architectures);
  }

  protected cachedIn(image: RemoteImage): string {
    return t().images.cachedIn([...new Set(image.local?.map((l) => l.project))].join(', '));
  }

  protected ref(image: RemoteImage): string {
    return reference(image);
  }

  protected when(at: string | null): string {
    return formatWhen(at);
  }

  protected absolute(at: string | null): string {
    return formatAbsolute(at);
  }

  protected bytes(value: number | null): string {
    return formatBytes(value);
  }
}
