import { ChangeDetectionStrategy, Component, computed, inject, input, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';

import { InstanceDetail } from '../../core/api-types';
import { ApiService } from '../../core/api.service';
import { AuthService } from '../../core/auth.service';
import { t } from '../../core/i18n';
import { formatAbsolute, formatWhen } from '../../shared/format';
import { CORRAL_UI, Pages } from '../../shared/ui';
import { InstanceActions } from './instance-actions';

type InstanceBackup = InstanceDetail['backups'][number];

/**
 * The instance's Backups tab: Incus's own backups of one instance, which expire (a stack's
 * backups to a target are features/backups, ADR 0020). The name typed stays until the backup is
 * made, and deleting one is confirmed.
 */
@Component({
  selector: 'corral-instance-backups',
  imports: [FormsModule, ...CORRAL_UI],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'flex flex-col gap-5' },
  template: `
    @let d = detail();
    <section class="flex flex-col gap-3 rounded-panel border border-line bg-surface p-5">
      <h2 class="text-section">{{ t().instance.backups.title }}</h2>
      <p class="text-small text-muted">{{ t().instance.backups.note }}</p>
      @if (auth.can('operator') && !d.copy_of) {
        <form ngNativeValidate class="flex flex-wrap items-start gap-2" (ngSubmit)="create()">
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
            <button corralButton="primary" type="submit" [busy]="running() === 'backup'" [disabled]="!!running() || !backupName.trim()">
              {{ running() === 'backup' ? t().common.creating : t().instance.backups.create }}
            </button>
          </div>
        </form>
        @if (createError()) {
          <corral-alert tone="danger">{{ createError() }}</corral-alert>
        }
      }
      <ul class="divide-y divide-line-soft">
        @for (b of pages.items(); track b.name) {
          <li class="flex flex-wrap items-center justify-between gap-2 py-2.5">
            <div>
              <span class="font-mono text-small font-medium">{{ b.name }}</span>
              <p class="text-meta text-muted"><span [title]="absolute(b.created_at)">{{ when(b.created_at) }}</span>{{ b.expires_at ? ' · ' + t().instance.expires(absolute(b.expires_at)) : '' }}</p>
            </div>
            <div class="flex gap-2">
              @if (auth.can('admin') && !d.copy_of) {
                <a corralButton size="sm" [href]="exportUrl(b.name)" download>{{ t().common.download }}</a>
              }
              @if (auth.can('operator') && !d.copy_of) {
                <button corralButton="ghost" size="sm" type="button" [disabled]="!!running()" (click)="askDelete(b)">{{ t().common.deleteEllipsis }}</button>
              }
            </div>
          </li>
        } @empty {
          <li class="py-6 text-center text-small text-muted">{{ t().instance.backups.empty }}</li>
        }
      </ul>
      <corral-pager [pages]="pages" [label]="t().instance.backups.pages" />
    </section>

    <corral-dialog [heading]="t().instance.backups.deleteHeading(deleting()?.name ?? '')" [open]="!!deleting()" [busy]="running() === 'backup-delete'" (closed)="deleting.set(null)">
      @if (deleting(); as b) {
        <p class="text-small">{{ t().instance.backups.deleteWarning(d.name, absolute(b.created_at)) }}</p>
        @if (deleteError()) {
          <corral-alert tone="danger">{{ deleteError() }}</corral-alert>
        }
        <div class="flex justify-end gap-2">
          <button corralButton type="button" [disabled]="running() === 'backup-delete'" (click)="deleting.set(null)">{{ t().common.cancel }}</button>
          <button corralButton="danger" type="button" [busy]="running() === 'backup-delete'" [disabled]="!!running()" (click)="remove(b)">
            {{ running() === 'backup-delete' ? t().common.deleting : t().instance.backups.deleteAction }}
          </button>
        </div>
      }
    </corral-dialog>
  `,
})
export class InstanceBackupsComponent {
  private readonly api = inject(ApiService);
  private readonly actions = inject(InstanceActions);
  protected readonly auth = inject(AuthService);
  protected readonly t = t;

  readonly detail = input.required<InstanceDetail>();

  protected readonly running = this.actions.running;
  protected readonly pages = new Pages(computed(() => this.detail().backups));

  protected backupName = '';
  protected backupHours = 24;
  protected readonly createError = signal('');

  protected readonly deleting = signal<InstanceBackup | null>(null);
  protected readonly deleteError = signal('');

  protected async create(): Promise<void> {
    const backup = this.backupName.trim();
    const { project, name } = this.detail();
    if (await this.actions.run('backup', this.createError,
      () => this.api.backupCreate(project, name, backup, this.backupHours), t().instance.backups.created(backup))) {
      this.backupName = '';
    }
  }

  protected exportUrl(backup: string): string {
    const { project, name } = this.detail();
    return this.api.backupExportUrl(project, name, backup);
  }

  protected askDelete(backup: InstanceBackup): void {
    this.deleteError.set('');
    this.deleting.set(backup);
  }

  protected async remove(backup: InstanceBackup): Promise<void> {
    const { project, name } = this.detail();
    if (await this.actions.run('backup-delete', this.deleteError,
      () => this.api.backupDelete(project, name, backup.name), t().instance.backups.deleted(backup.name))) {
      this.deleting.set(null);
    }
  }

  protected when(at: string | null): string {
    return formatWhen(at);
  }

  protected absolute(at: string | null): string {
    return formatAbsolute(at);
  }
}
