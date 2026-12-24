import { ChangeDetectionStrategy, Component, DestroyRef, OnInit, computed, inject, input, output, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { RouterLink } from '@angular/router';

import { Backup } from '../../core/api-types';
import { ApiService } from '../../core/api.service';
import { AuthService } from '../../core/auth.service';
import { t } from '../../core/i18n';
import { firstLine, formatAbsolute, formatBytes, formatInZone, formatWhen } from '../../shared/format';
import { principal } from '../../shared/principal';
import { CORRAL_UI, Pages, ToastService } from '../../shared/ui';
import { BackupFeed } from './backup-feed';
import { BackupProblem, complete, deletionFailed, lostWith, problem } from './backup-rows';
import { offered } from './restore-map';
import { VerifyDialogComponent } from './verify-dialog.component';

/** The backups of one stack, or of every stack when `stack` is null (ADR 0020). */
@Component({
  selector: 'corral-backup-list',
  imports: [FormsModule, RouterLink, VerifyDialogComponent, ...CORRAL_UI],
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
      @for (left of copiesLeft(); track left.id) {
        <corral-alert tone="warning">
          <span>{{ t().backups.copy.leftOf(left.stack, left.member, absolute(left.since)) }}</span>
          @if (left.error) {
            <span class="min-w-0 break-words">{{ firstLine(left.error) }}</span>
          }
          @if (left.operation !== null) {
            <a [routerLink]="['/operations', left.operation]" class="underline">{{ t().backups.schedule.seeOperation(left.operation) }}</a>
          }
        </corral-alert>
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
                  <td corralTd>
                    @if (backup.stack_deleted) {
                      <span class="flex items-center gap-2"><code>{{ backup.stack }}</code><corral-badge>{{ t().backups.history.stackDeleted }}</corral-badge></span>
                    } @else {
                      <a [routerLink]="['/stacks', backup.stack]" class="font-mono text-accent hover:underline">{{ backup.stack }}</a>
                    }
                  </td>
                }
                <td corralTd><time [attr.datetime]="backup.created_at" [title]="absolute(backup.created_at)">{{ when(backup.created_at) }}</time></td>
                <td corralTd class="font-mono">{{ backup.target }}</td>
                <td corralTd>
                  <span class="flex flex-col items-start gap-1">
                    <corral-status-pill kind="backup" [status]="deletionFailed(backup) ? 'delete-failed' : backup.status" />
                    @if (problem(backup); as found) {
                      <span class="max-w-80 text-meta break-words whitespace-normal" [class]="found.kind === 'later' ? 'text-warning' : 'text-danger'">{{ problemText(found) }}</span>
                      @if (found.rest !== null) {
                        <a [routerLink]="['/operations', found.rest]" class="text-meta text-accent hover:underline">{{ t().backups.history.rest(found.rest) }}</a>
                      }
                    }
                    @if (backup.check_error) {
                      <span class="max-w-80 text-meta break-words whitespace-normal" [class]="backup.status === 'stored' ? 'text-danger' : 'text-warning'">{{ t().backups.history.checkFailed(firstLine(backup.check_error)) }}</span>
                    }
                    @if (backup.verify_error && !backup.verifying) {
                      <span class="max-w-80 text-meta break-words whitespace-normal text-warning">{{ t().backups.history.verifyFailed(firstLine(backup.verify_error)) }}</span>
                    }
                  </span>
                </td>
                <td corralTd class="text-right">{{ bytes(backup.bytes_read) }}</td>
                <td corralTd class="text-right">{{ bytes(backup.bytes_added) }}</td>
                <td corralTd><span [title]="backup.scheduled_for ? dueText(backup.scheduled_for) : ''">{{ principal(backup.created_by) }}</span></td>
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
                              [disabled]="isChecking(backup) || backup.verifying" (click)="check(backup)">
                        {{ isChecking(backup) ? t().backups.checking : t().backups.check }}
                      </button>
                      <button corralButton="ghost" size="sm" type="button" [busy]="backup.verifying"
                              [disabled]="isChecking(backup) || backup.verifying" (click)="verifying.set(backup)">
                        {{ backup.verifying ? t().backups.history.verifying : t().backups.history.verify }}
                      </button>
                    }
                    @if (backup.deletable && auth.can('admin')) {
                      <button corralButton="ghost" size="sm" type="button" (click)="startDelete(backup)">{{ t().backups.history.delete }}</button>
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

    <corral-verify-dialog [backup]="verifying()" [feed]="feed" (closed)="verifying.set(null)" />

    <corral-dialog [heading]="deleteHeading()" [open]="!!deleting()" [busy]="removing()" (closed)="deleting.set(null)">
      @if (deleting(); as backup) {
        <p class="text-small">{{ t().backups.history.deleteExplain }}</p>
        @if (lost(); as what) {
          <corral-alert tone="warning">{{ what === 'only' ? t().backups.history.deleteOnly : t().backups.history.deleteNewest }}</corral-alert>
        }
        <form ngNativeValidate class="flex flex-col gap-4" (ngSubmit)="remove(backup)">
          <corral-field [label]="t().common.typeToConfirm(backup.stack)" controlId="delete-backup">
            <input corralControl id="delete-backup" name="confirm" class="font-mono" autocomplete="off" [(ngModel)]="confirmation" />
          </corral-field>
          @if (deleteError()) {
            <corral-alert tone="danger">{{ deleteError() }}</corral-alert>
          }
          <div class="flex justify-end gap-2">
            <button corralButton type="button" [disabled]="removing()" (click)="deleting.set(null)">{{ t().common.cancel }}</button>
            <button corralButton="danger" type="submit" [busy]="removing()" [disabled]="removing() || confirmation !== backup.stack">
              {{ removing() ? t().common.deleting : t().backups.history.deleteConfirm }}
            </button>
          </div>
        </form>
      }
    </corral-dialog>
  `,
})
export class BackupListComponent implements OnInit {
  private readonly toasts = inject(ToastService);
  protected readonly auth = inject(AuthService);
  protected readonly t = t;
  protected readonly checkable = complete;
  protected readonly deletionFailed = deletionFailed;
  protected readonly problem = problem;
  protected readonly firstLine = firstLine;
  protected readonly principal = principal;
  protected readonly restoreOffered = offered;

  readonly stack = input<string | null>(null);
  readonly heading = input.required<string>();
  readonly settled = output<void>();

  protected readonly feed = new BackupFeed(inject(ApiService), () => this.stack(), () => this.settled.emit());
  protected readonly isChecking = (backup: Backup) => backup.checking || this.feed.asked().has(backup.id);
  protected readonly rows = computed(() => this.feed.view()?.backups ?? []);
  protected readonly copiesLeft = computed(() => this.feed.view()?.copies_left ?? []);
  protected readonly pages = new Pages(this.rows);
  /** The stack's volumes marked for backup; undefined until read. */
  readonly volumes = computed(() => this.feed.view()?.volumes);
  /** One stack's: what its manifest schedules, null when nothing; undefined until read. */
  readonly schedule = computed(() => this.feed.view()?.schedule);
  readonly runs = computed(() => this.feed.view()?.runs ?? []);
  readonly copy = computed(() => this.feed.view()?.copy ?? null);

  protected readonly verifying = signal<Backup | null>(null);
  protected readonly deleting = signal<Backup | null>(null);
  protected readonly removing = signal(false);
  protected readonly deleteError = signal('');
  protected confirmation = '';
  protected readonly deleteHeading = computed(() => {
    const backup = this.deleting();
    return backup ? t().backups.history.deleteHeading(backup.stack, formatAbsolute(backup.created_at)) : '';
  });
  protected readonly lost = computed(() => {
    const backup = this.deleting();
    return backup && lostWith(backup, this.rows());
  });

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

  protected startDelete(backup: Backup): void {
    this.confirmation = '';
    this.deleteError.set('');
    this.deleting.set(backup);
  }

  protected async remove(backup: Backup): Promise<void> {
    if (this.confirmation !== backup.stack) {
      return;
    }
    this.removing.set(true);
    this.deleteError.set('');
    const refused = await this.feed.remove(backup);
    this.removing.set(false);
    if (refused) {
      this.deleteError.set(refused);
      return;
    }
    this.deleting.set(null);
    this.toasts.show(t().backups.history.deleteStarted);
  }

  protected problemText(found: BackupProblem): string {
    const words = t().backups.history;
    switch (found.kind) {
      case 'later':
        return words.laterFailed(found.line);
      case 'delete':
        return words.deleteFailed(found.line);
      default:
        return found.line;
    }
  }

  protected dueText(due: string): string {
    const view = this.feed.view();
    return t().backups.history.scheduledFor(formatInZone(due, view?.time_zone ?? view?.schedule?.time_zone));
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
