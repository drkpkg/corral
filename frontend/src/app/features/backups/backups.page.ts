import { ChangeDetectionStrategy, Component, computed, inject, signal, viewChild } from '@angular/core';
import { FormsModule } from '@angular/forms';

import { apiErrorMessage } from '../../core/api-error';
import { BackupTarget, BackupTargetsView } from '../../core/api-types';
import { ApiService } from '../../core/api.service';
import { AuthService } from '../../core/auth.service';
import { t } from '../../core/i18n';
import { formatAbsolute, formatWhen } from '../../shared/format';
import { CORRAL_UI, Pages, ToastService } from '../../shared/ui';
import { BackupListComponent } from './backup-list.component';
import { RecoveryKeyComponent } from './recovery-key.component';
import { TargetFormComponent } from './target-form.component';
import { kindLabel, location } from './targets';

/** Where backups go (ADR 0020). Targets belong to the cluster and are managed by admins. */
@Component({
  selector: 'corral-backups',
  imports: [FormsModule, BackupListComponent, RecoveryKeyComponent, TargetFormComponent, ...CORRAL_UI],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <corral-page-header [heading]="t().backups.title">
      <button corralButton type="button" (click)="refresh()" [busy]="loading()">{{ loading() ? t().common.refreshing : t().common.refresh }}</button>
      @if (auth.can('admin')) {
        <button corralButton="primary" type="button" [disabled]="!view() || form().saving()" (click)="edit(null)">{{ t().backups.add }}</button>
      }
    </corral-page-header>
    @if (error()) {
      <corral-alert tone="danger">
        <span>{{ error() }}</span>
        <button corralButton size="sm" type="button" class="ml-auto" (click)="error.set('')">{{ t().common.close }}</button>
      </corral-alert>
    }

    @if (view(); as v) {
      @if (v.recovery_key.exists) {
        <corral-recovery-key [state]="v.recovery_key" (downloaded)="load()" />
      }
    }

    <section class="overflow-hidden rounded-panel border border-line bg-surface" [attr.aria-label]="t().backups.targets">
      <h2 class="border-b border-line-soft px-5 py-3.5 text-section">{{ t().backups.targets }}</h2>
      @if (view()?.targets?.length) {
        <div class="overflow-x-auto">
          <table corralTable>
            <thead>
              <tr corralTr>
                <th corralTh>{{ t().common.name }}</th><th corralTh>{{ t().common.type }}</th><th corralTh>{{ t().backups.where }}</th>
                <th corralTh>{{ t().backups.encryption }}</th><th corralTh>{{ t().backups.lastCheck }}</th>
                @if (auth.can('admin')) { <th corralTh><span class="sr-only">{{ t().backups.actions }}</span></th> }
              </tr>
            </thead>
            <tbody>
              @for (target of pages.items(); track target.name) {
                <tr corralTr>
                  <td corralTd class="font-mono font-medium">{{ target.name }}</td>
                  <td corralTd>{{ kindLabel(target.kind) }}</td>
                  <td corralTd>
                    <span class="flex flex-col items-start gap-1">
                      <span class="font-mono text-small break-all">{{ location(target) }}</span>
                      @if (target.insecure) {
                        <corral-badge tone="warning">{{ t().backups.insecureBadge }}</corral-badge>
                        @if (t().backups.kindHints[target.kind]; as hint) {
                          <span class="text-meta text-warning">{{ hint }}</span>
                        }
                      }
                    </span>
                  </td>
                  <td corralTd>
                    <span class="flex flex-col items-start gap-1">
                      <corral-badge [tone]="target.encrypted ? 'success' : 'warning'">{{ target.encrypted ? t().backups.encrypted : t().backups.unencrypted }}</corral-badge>
                      @if (!target.encrypted) {
                        <span class="text-meta text-warning">{{ t().backups.unencryptedNote }}</span>
                      }
                    </span>
                  </td>
                  <td corralTd>
                    @if (target.checked_at) {
                      <span class="flex flex-col items-start gap-1">
                        <span class="flex items-center gap-2">
                          <corral-badge [tone]="target.check_error ? 'danger' : 'success'">{{ target.check_error ? t().backups.checkFailed : t().backups.checkOk }}</corral-badge>
                          <time [attr.datetime]="target.checked_at" [title]="absolute(target.checked_at)">{{ when(target.checked_at) }}</time>
                        </span>
                        @if (target.check_error) {
                          <span class="text-meta text-danger">{{ target.check_error }}</span>
                        }
                      </span>
                    } @else {
                      <span class="text-muted">{{ t().backups.neverChecked }}</span>
                    }
                  </td>
                  @if (auth.can('admin')) {
                    <td corralTd class="text-right whitespace-nowrap">
                      <button corralButton="ghost" size="sm" type="button" [busy]="checking().has(target.name)"
                              [disabled]="checking().has(target.name)" (click)="check(target)">
                        {{ checking().has(target.name) ? t().backups.checking : t().backups.check }}
                      </button>
                      <button corralButton="ghost" size="sm" type="button" [disabled]="form().saving()" (click)="edit(target)">{{ t().common.edit }}</button>
                      <button corralButton="ghost" size="sm" type="button" (click)="startDelete(target)">{{ t().common.deleteEllipsis }}</button>
                    </td>
                  }
                </tr>
              }
            </tbody>
          </table>
        </div>
        <corral-pager [pages]="pages" [label]="t().backups.pages" />
      } @else if (view()) {
        <corral-empty-state [heading]="t().backups.empty">
          @if (auth.can('admin')) {
            <button corralButton size="sm" type="button" [disabled]="form().saving()" (click)="edit(null)">{{ t().backups.add }}</button>
          }
        </corral-empty-state>
      } @else if (loading()) {
        <p class="px-5 py-4 text-small text-muted">{{ t().common.loading }}</p>
      }
    </section>

    <corral-backup-list [heading]="t().backups.history.allStacks" />

    <corral-target-form (saved)="load()" (failed)="error.set($event)" />

    <corral-dialog [heading]="t().backups.deleteHeading(deleting()?.name ?? '')" [open]="!!deleting()" [busy]="removing()" (closed)="deleting.set(null)">
      @if (deleting(); as target) {
        <p class="text-small">{{ t().backups.deleteExplain }}</p>
        @if (target.used_by.length) {
          <corral-alert tone="warning">{{ t().backups.deleteUsed(target.used_by.join(', ')) }}</corral-alert>
        }
        <form ngNativeValidate class="flex flex-col gap-4" (ngSubmit)="remove(target)">
          <corral-field [label]="t().common.typeToConfirm(target.name)" controlId="delete-target">
            <input corralControl id="delete-target" name="confirm" class="font-mono" autocomplete="off" [(ngModel)]="confirmation" />
          </corral-field>
          @if (deleteError()) {
            <corral-alert tone="danger">{{ deleteError() }}</corral-alert>
          }
          <div class="flex justify-end gap-2">
            <button corralButton type="button" [disabled]="removing()" (click)="deleting.set(null)">{{ t().common.cancel }}</button>
            <button corralButton="danger" type="submit" [busy]="removing()" [disabled]="removing() || confirmation !== target.name">
              {{ removing() ? t().common.deleting : t().backups.deleteTarget }}
            </button>
          </div>
        </form>
      }
    </corral-dialog>
  `,
})
export class BackupsPage {
  private readonly api = inject(ApiService);
  private readonly toasts = inject(ToastService);
  protected readonly auth = inject(AuthService);
  protected readonly t = t;
  protected readonly location = location;
  protected readonly kindLabel = kindLabel;
  protected readonly form = viewChild.required(TargetFormComponent);
  private readonly list = viewChild.required(BackupListComponent);

  protected readonly view = signal<BackupTargetsView | null>(null);
  protected readonly pages = new Pages(computed(() => this.view()?.targets ?? []));
  protected readonly loading = signal(false);
  protected readonly error = signal('');
  protected readonly checking = signal<ReadonlySet<string>>(new Set());
  protected readonly deleting = signal<BackupTarget | null>(null);
  protected readonly removing = signal(false);
  protected readonly deleteError = signal('');
  protected confirmation = '';

  constructor() {
    void this.load();
  }

  protected refresh(): void {
    void this.load();
    void this.list().reload();
  }

  protected async load(): Promise<void> {
    this.loading.set(true);
    this.error.set('');
    try {
      this.view.set(await this.api.backupTargets());
    } catch (error) {
      this.error.set(apiErrorMessage(error, t().backups.readFailed));
    } finally {
      this.loading.set(false);
    }
  }

  protected edit(target: BackupTarget | null): void {
    this.form().open(this.view()!.kinds, target);
  }

  protected async check(target: BackupTarget): Promise<void> {
    this.checking.update((names) => new Set(names).add(target.name));
    this.error.set('');
    try {
      const checked = await this.api.checkBackupTarget(target.name);
      this.view.update((v) => v && { ...v, targets: v.targets.map((o) => (o.name === checked.name ? checked : o)) });
      if (!checked.check_error) {
        this.toasts.show(t().backups.checked(checked.name));
      }
    } catch (error) {
      this.error.set(apiErrorMessage(error, t().backups.checkRequestFailed));
    } finally {
      this.checking.update((names) => new Set([...names].filter((n) => n !== target.name)));
    }
  }

  protected startDelete(target: BackupTarget): void {
    this.confirmation = '';
    this.deleteError.set('');
    this.deleting.set(target);
  }

  protected async remove(target: BackupTarget): Promise<void> {
    if (this.confirmation !== target.name) {
      return;
    }
    this.removing.set(true);
    this.deleteError.set('');
    try {
      await this.api.deleteBackupTarget(target.name);
      this.deleting.set(null);
      this.toasts.show(t().backups.deleted(target.name));
      this.refresh();
    } catch (error) {
      this.deleteError.set(apiErrorMessage(error, t().backups.deleteFailed));
    } finally {
      this.removing.set(false);
    }
  }

  protected when(at: string | null): string {
    return formatWhen(at);
  }

  protected absolute(at: string | null): string {
    return formatAbsolute(at);
  }
}
