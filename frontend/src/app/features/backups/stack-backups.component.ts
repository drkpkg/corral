import { ChangeDetectionStrategy, Component, OnInit, computed, inject, input, output, signal, viewChild } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { RouterLink } from '@angular/router';

import { apiErrorMessage } from '../../core/api-error';
import { BackupTarget } from '../../core/api-types';
import { ApiService } from '../../core/api.service';
import { AuthService } from '../../core/auth.service';
import { t } from '../../core/i18n';
import { firstLine, formatAbsolute } from '../../shared/format';
import { CORRAL_UI, ToastService } from '../../shared/ui';
import { BackupListComponent } from './backup-list.component';
import { BackupScheduleComponent } from './backup-schedule.component';
import { commandLine } from './schedule';

/** A stack page's scheduled backups, its list of backups, and taking one by hand (ADR 0020). */
@Component({
  selector: 'corral-stack-backups',
  imports: [FormsModule, RouterLink, BackupListComponent, BackupScheduleComponent, ...CORRAL_UI],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'block' },
  template: `
    @if (copy(); as c) {
      <corral-alert class="mb-4" [tone]="c.status === 'left' ? 'warning' : 'info'">
        <span>{{ c.status === 'left' ? t().backups.copy.left(c.member, absolute(c.since)) : t().backups.copy[c.status](c.member) }}</span>
        @if (c.error) {
          <span class="min-w-0 break-words">{{ firstLine(c.error) }}</span>
        }
        @if (c.operation !== null) {
          <a [routerLink]="['/operations', c.operation]" class="underline">{{ t().backups.schedule.seeOperation(c.operation) }}</a>
        }
      </corral-alert>
    }
    @if (schedule(); as declared) {
      <corral-backup-schedule class="mb-4" [schedule]="declared" [runs]="runs()" [copy]="copy()" />
    }
    <corral-backup-list [stack]="stack()" [heading]="t().backups.title" (settled)="changed.emit()">
      @if (canStart()) {
        <button section-actions corralButton="primary" size="sm" type="button" (click)="open()">{{ t().backups.history.now }}</button>
      }
      @if (noVolumes()) {
        <p section-notice>{{ t().backups.history.noVolumes }}</p>
      } @else if (schedule() === null) {
        <p section-notice class="text-muted">{{ t().backups.history.notScheduled }}</p>
      }
      @if (noTargets()) {
        <p section-notice><a routerLink="/backups" class="text-accent hover:underline">{{ t().backups.history.addTarget }}</a></p>
      }
      @if (error()) {
        <corral-alert section-notice tone="danger">{{ error() }}</corral-alert>
      }
    </corral-backup-list>

    <corral-dialog [heading]="t().backups.history.heading(stack())" [open]="isOpen()" [busy]="starting()" (closed)="isOpen.set(false)">
      @if (isOpen()) {
        <form class="flex flex-col gap-4" (ngSubmit)="start()">
          <p class="text-small text-muted">{{ t().backups.history.volumes(volumeNames()) }}</p>
          @if (schedule()?.pre?.length) {
            <div class="flex flex-col gap-1 text-small text-muted">
              <p>{{ t().backups.history.preFirst }}</p>
              <ol class="flex flex-col gap-1">
                @for (command of schedule()?.pre; track $index) {
                  <li><code class="break-all">{{ commandLine(command.exec) }}</code> {{ t().backups.schedule.preIn(command.service) }}</li>
                }
              </ol>
            </div>
          }
          <corral-field [label]="t().backups.history.target" controlId="backup-target">
            <select corralControl id="backup-target" name="target" [(ngModel)]="target">
              @for (option of targets(); track option.name) {
                <option [value]="option.name">{{ option.name === schedule()?.target ? t().backups.history.declaredTarget(option.name) : option.name }}</option>
              }
            </select>
          </corral-field>
          @if (dialogError()) {
            <corral-alert tone="danger">{{ dialogError() }}</corral-alert>
          }
          <div class="flex justify-end gap-2">
            <button corralButton type="button" [disabled]="starting()" (click)="isOpen.set(false)">{{ t().common.cancel }}</button>
            <button corralButton="primary" type="submit" [busy]="starting()" [disabled]="starting()">
              {{ starting() ? t().backups.history.starting : t().backups.history.now }}
            </button>
          </div>
        </form>
      }
    </corral-dialog>
  `,
})
export class StackBackupsComponent implements OnInit {
  private readonly api = inject(ApiService);
  private readonly toasts = inject(ToastService);
  private readonly auth = inject(AuthService);
  protected readonly t = t;
  protected readonly commandLine = commandLine;
  protected readonly firstLine = firstLine;
  protected readonly absolute = formatAbsolute;

  readonly stack = input.required<string>();
  /** A backup started or finished: the stack's last operation is another now. */
  readonly changed = output<void>();

  private readonly list = viewChild(BackupListComponent);
  protected readonly targets = signal<BackupTarget[] | null>(null);
  protected readonly isOpen = signal(false);
  protected readonly starting = signal(false);
  protected readonly error = signal('');
  protected readonly dialogError = signal('');
  protected target = '';

  private readonly volumes = computed(() => this.list()?.volumes());
  protected readonly schedule = computed(() => this.list()?.schedule());
  protected readonly runs = computed(() => this.list()?.runs() ?? []);
  protected readonly copy = computed(() => this.list()?.copy() ?? null);
  protected readonly volumeNames = computed(() => this.volumes()?.join(', ') ?? '');
  protected readonly noVolumes = computed(() => this.volumes()?.length === 0);
  private readonly ready = computed(() => this.auth.can('operator') && !!this.volumes()?.length);
  protected readonly canStart = computed(() => this.ready() && !!this.targets()?.length);
  protected readonly noTargets = computed(() => this.ready() && this.targets()?.length === 0);

  async ngOnInit(): Promise<void> {
    if (!this.auth.can('operator')) {
      return;
    }
    try {
      this.targets.set((await this.api.backupTargets()).targets);
    } catch (error) {
      this.error.set(apiErrorMessage(error, t().backups.history.targetsFailed));
    }
  }

  protected open(): void {
    const targets = this.targets()!;
    const declared = this.schedule()?.target;
    this.target = (targets.find((target) => target.name === declared) ?? targets[0]).name;
    this.error.set('');
    this.dialogError.set('');
    this.isOpen.set(true);
  }

  protected async start(): Promise<void> {
    const stack = this.stack();
    this.starting.set(true);
    this.dialogError.set('');
    try {
      await this.api.createStackBackup(stack, this.target);
      this.isOpen.set(false);
      this.toasts.show(t().backups.history.started(stack));
      this.changed.emit();
      await this.list()?.reload();
    } catch (error) {
      const message = apiErrorMessage(error, t().backups.history.startFailed);
      (this.isOpen() ? this.dialogError : this.error).set(message);
    } finally {
      this.starting.set(false);
    }
  }
}
