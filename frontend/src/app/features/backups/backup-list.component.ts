import { ChangeDetectionStrategy, Component, DestroyRef, OnInit, computed, inject, input, output } from '@angular/core';
import { RouterLink } from '@angular/router';

import { Backup } from '../../core/api-types';
import { ApiService } from '../../core/api.service';
import { AuthService } from '../../core/auth.service';
import { t } from '../../core/i18n';
import { formatAbsolute, formatBytes, formatWhen } from '../../shared/format';
import { CORRAL_UI, Pages, ToastService } from '../../shared/ui';
import { BackupFeed, checkable } from './backup-feed';
import { offered } from './restore-map';

/** The backups of one stack, or of every stack when `stack` is null (ADR 0020). */
@Component({
  selector: 'corral-backup-list',
  imports: [RouterLink, ...CORRAL_UI],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'block rounded-panel border border-line bg-surface' },
  template: `
    <header class="flex flex-wrap items-center justify-between gap-3 border-b border-line-soft px-5 py-3.5">
      <div class="flex items-center gap-1">
        <h2 class="text-section">{{ heading() }}</h2>
        <corral-tip [text]="t().backups.history.statesTip" />
      </div>
      <ng-content select="[section-actions]" />
    </header>
    <div class="flex flex-col items-start gap-2 px-5 py-3 text-small empty:hidden">
      <ng-content select="[section-notice]" />
      @if (feed.error()) {
        <corral-alert tone="danger">{{ feed.error() }}</corral-alert>
      }
    </div>
    @if (rows().length) {
      <div class="overflow-x-auto">
        <table corralTable [dense]="true">
          <thead>
            <tr corralTr>
              @if (!stack()) { <th corralTh>{{ t().backups.history.stack }}</th> }
              <th corralTh>{{ t().backups.history.date }}</th>
              <th corralTh>{{ t().backups.history.target }}</th>
              <th corralTh>{{ t().backups.history.status }}</th>
              <th corralTh class="text-right">{{ t().backups.history.size }}</th>
              <th corralTh class="text-right">{{ t().backups.history.sent }}</th>
              <th corralTh>{{ t().backups.history.who }}</th>
              <th corralTh>{{ t().backups.history.operation }}</th>
              @if (auth.can('operator')) { <th corralTh><span class="sr-only">{{ t().backups.actions }}</span></th> }
            </tr>
          </thead>
          <tbody>
            @for (backup of pages.items(); track backup.id) {
              <tr corralTr>
                @if (!stack()) {
                  <td corralTd><a [routerLink]="['/stacks', backup.stack]" class="font-mono text-accent hover:underline">{{ backup.stack }}</a></td>
                }
                <td corralTd><time [attr.datetime]="backup.created_at" [title]="absolute(backup.created_at)">{{ when(backup.created_at) }}</time></td>
                <td corralTd class="font-mono">{{ backup.target }}</td>
                <td corralTd>
                  <span class="flex flex-col items-start gap-1">
                    <corral-status-pill kind="backup" [status]="backup.status" />
                    @if (backup.error) {
                      <span class="max-w-80 whitespace-normal text-meta text-danger">{{ backup.error }}</span>
                    }
                    @if (backup.check_error) {
                      <span class="max-w-80 whitespace-normal text-meta text-danger">{{ t().backups.history.checkFailed(backup.check_error) }}</span>
                    }
                  </span>
                </td>
                <td corralTd class="text-right">{{ bytes(backup.bytes_read) }}</td>
                <td corralTd class="text-right">{{ bytes(backup.bytes_added) }}</td>
                <td corralTd>{{ backup.created_by }}</td>
                <td corralTd>
                  @if (backup.operation !== null) {
                    <a [routerLink]="['/operations', backup.operation]" class="font-mono text-accent hover:underline">{{ backup.operation }}</a>
                  }
                </td>
                @if (auth.can('operator')) {
                  <td corralTd class="text-right whitespace-nowrap">
                    @if (restoreOffered(backup)) {
                      <a corralButton="ghost" size="sm" [routerLink]="['/backups', backup.id, 'restore']">{{ t().backups.history.restore }}</a>
                    }
                    @if (checkable(backup)) {
                      <button corralButton="ghost" size="sm" type="button" [busy]="isChecking(backup)"
                              [disabled]="isChecking(backup)" (click)="check(backup)">
                        {{ isChecking(backup) ? t().backups.checking : t().backups.check }}
                      </button>
                    }
                  </td>
                }
              </tr>
            }
          </tbody>
        </table>
      </div>
      <corral-pager [pages]="pages" [label]="t().backups.history.pages" />
    } @else if (feed.view()) {
      <corral-empty-state [heading]="t().backups.history.empty" />
    } @else if (!feed.error()) {
      <p class="px-5 py-4 text-small text-muted">{{ t().common.loading }}</p>
    }
  `,
})
export class BackupListComponent implements OnInit {
  private readonly toasts = inject(ToastService);
  protected readonly auth = inject(AuthService);
  protected readonly t = t;
  protected readonly checkable = checkable;
  protected readonly restoreOffered = offered;

  readonly stack = input<string | null>(null);
  readonly heading = input.required<string>();
  readonly settled = output<void>();

  protected readonly feed = new BackupFeed(inject(ApiService), () => this.stack(), () => this.settled.emit());
  protected readonly isChecking = (backup: Backup) => backup.checking || this.feed.asked().has(backup.id);
  protected readonly rows = computed(() => this.feed.view()?.backups ?? []);
  protected readonly pages = new Pages(this.rows);
  /** The stack's volumes marked for backup; undefined until read. */
  readonly volumes = computed(() => this.feed.view()?.volumes);

  constructor() {
    inject(DestroyRef).onDestroy(() => this.feed.stop());
  }

  ngOnInit(): void {
    void this.reload();
  }

  reload(): Promise<void> {
    return this.feed.reload();
  }

  protected async check(backup: Backup): Promise<void> {
    if (await this.feed.check(backup)) {
      this.toasts.show(t().backups.history.checkStarted);
    }
  }

  protected bytes(value: number | null): string {
    return formatBytes(value);
  }

  protected when(at: string): string {
    return formatWhen(at);
  }

  protected absolute(at: string): string {
    return formatAbsolute(at);
  }
}
