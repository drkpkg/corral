import { ChangeDetectionStrategy, Component, computed, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { RouterLink } from '@angular/router';

import { apiErrorMessage } from '../../core/api-error';
import { CachedImage, ImageActionResult, ImagesView } from '../../core/api-types';
import { ApiService } from '../../core/api.service';
import { AuthService } from '../../core/auth.service';
import { t } from '../../core/i18n';
import { UNKNOWN, formatAbsolute, formatBytes, formatWhen } from '../../shared/format';
import { CORRAL_UI, Pages, ToastService } from '../../shared/ui';
import { imageOf } from '../instances/new-instance';

/**
 * The images of every project: what Incus downloaded to create instances, and what an admin
 * pulled ahead of a create. No instance depends on its image, so deleting one only frees the pool.
 */
@Component({
  selector: 'corral-images',
  imports: [FormsModule, RouterLink, ...CORRAL_UI],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <corral-page-header [heading]="t().images.title">
      <button corralButton type="button" (click)="load()" [busy]="loading()">{{ loading() ? t().common.refreshing : t().common.refresh }}</button>
    </corral-page-header>
    @if (error()) {
      <corral-alert tone="danger">{{ error() }}</corral-alert>
    }

    @if (auth.can('admin')) {
      <section class="rounded-panel border border-line bg-surface" [attr.aria-label]="t().images.pullHeading">
        <div class="flex items-center gap-1 border-b border-line-soft px-5 py-3.5">
          <h2 class="text-section">{{ t().images.pullHeading }}</h2>
          <corral-tip [text]="t().images.pullTip" />
        </div>
        <!-- The button drops by the label's height to line up with the inputs. -->
        <form ngNativeValidate class="flex flex-wrap items-start gap-4 px-5 py-4" (ngSubmit)="pull()">
          <corral-field [label]="t().common.image" controlId="pull-image" [hint]="t().common.imageHint">
            <input corralControl id="pull-image" name="image" class="w-80 font-mono" required list="pull-images" [(ngModel)]="reference" />
            <datalist id="pull-images">
              @for (image of suggestions; track image) { <option [value]="image"></option> }
            </datalist>
          </corral-field>
          <corral-field [label]="t().common.type" controlId="pull-type">
            <select corralControl id="pull-type" name="type" [(ngModel)]="type">
              <option value="container">{{ t().common.container }}</option>
              <option value="vm">{{ t().common.virtualMachine }}</option>
            </select>
          </corral-field>
          <corral-field [label]="t().common.project" controlId="pull-project">
            <input corralControl id="pull-project" name="project" class="w-40 font-mono" required [(ngModel)]="project" />
          </corral-field>
          <div class="pt-6.5">
            <button corralButton="primary" type="submit" [busy]="pulling()" [disabled]="pulling() || !reference || !project">
              {{ pulling() ? t().images.pulling : t().common.download }}
            </button>
          </div>
        </form>
      </section>
    }

    <section class="overflow-hidden rounded-panel border border-line bg-surface" [attr.aria-label]="t().images.title">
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
                    <button corralButton="ghost" size="sm" type="button" (click)="deleting.set(image)">{{ t().common.deleteEllipsis }}</button>
                  </td>
                }
              </tr>
            } @empty {
              <tr corralTr><td corralTd colspan="7" class="py-8 text-center text-muted">{{ images() ? t().images.empty : t().common.loading }}</td></tr>
            }
          </tbody>
        </table>
      </div>
      <corral-pager [pages]="pages" [label]="t().images.pages" />
    </section>

    <corral-dialog [heading]="t().images.deleteHeading(deleting()?.description ?? '')" [open]="!!deleting()" (closed)="deleting.set(null)">
      @if (deleting(); as image) {
        <p class="text-small">
          {{ t().images.deleteExplain(bytes(image.size), image.made_from.length > 0) }}
        </p>
        <div class="flex justify-end gap-2">
          <button corralButton type="button" (click)="deleting.set(null)">{{ t().common.cancel }}</button>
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
  protected readonly suggestions = ['images:debian/13', 'images:ubuntu/24.04', 'images:alpine/3.22', 'docker.io/library/nginx:1.27'];

  protected readonly images = signal<ImagesView | null>(null);
  protected readonly pages = new Pages(computed(() => this.images()?.images ?? []));
  protected readonly loading = signal(false);
  protected readonly busy = signal(false);
  protected readonly pulling = signal(false);
  protected readonly error = signal('');
  protected readonly deleting = signal<CachedImage | null>(null);
  protected reference = '';
  protected type: 'container' | 'vm' = 'container';
  protected project = 'default';

  constructor() {
    void this.load();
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

  protected async pull(): Promise<void> {
    this.pulling.set(true);
    this.error.set('');
    try {
      const reference = this.reference.trim();
      this.report(await this.api.pullImage(this.project, imageOf(reference), this.type), t().images.pulled(reference));
      this.reference = '';
      await this.load();
    } catch (error) {
      this.error.set(apiErrorMessage(error, t().images.pullFailed));
    } finally {
      this.pulling.set(false);
    }
  }

  protected async deleteImage(image: CachedImage): Promise<void> {
    this.busy.set(true);
    this.error.set('');
    try {
      this.report(await this.api.deleteImage(image.project, image.fingerprint),
                  t().images.deleted(image.description ?? image.fingerprint.slice(0, 12)));
      this.deleting.set(null);
      await this.load();
    } catch (error) {
      this.error.set(apiErrorMessage(error, t().images.deleteFailed));
    } finally {
      this.busy.set(false);
    }
  }

  /** `unknown` is Incus still working past the wait: its own message says so. */
  private report(result: ImageActionResult, succeeded: string): void {
    if (result.outcome === 'failed') {
      this.error.set(result.message);
    } else {
      this.toasts.show(result.outcome === 'succeeded' ? succeeded : result.message);
    }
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
