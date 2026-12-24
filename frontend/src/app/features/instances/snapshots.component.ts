import { ChangeDetectionStrategy, Component, computed, effect, inject, input, signal, untracked } from '@angular/core';
import { FormsModule } from '@angular/forms';

import { InstanceDetail } from '../../core/api-types';
import { ApiService } from '../../core/api.service';
import { AuthService } from '../../core/auth.service';
import { t } from '../../core/i18n';
import { Draft } from '../../shared/draft';
import { formatAbsolute, formatWhen } from '../../shared/format';
import { CORRAL_UI, Pages } from '../../shared/ui';
import { InstanceActions } from './instance-actions';

const PRESETS = ['', '@hourly', '@daily', '@weekly', '@monthly'];

export interface ScheduleForm {
  every: string;
  cron: string;
  expiry: string;
  stopped: boolean;
}

/** The schedule form for the instance's `snapshots.*` keys. */
export function scheduleOf(config: Record<string, string>): ScheduleForm {
  const every = config['snapshots.schedule'] ?? '';
  const preset = PRESETS.includes(every);
  return {
    every: preset ? every : 'cron',
    cron: preset ? '' : every,
    expiry: config['snapshots.expiry'] ?? '',
    stopped: config['snapshots.schedule.stopped'] === 'true',
  };
}

/** The config keys the schedule form changes: what to set, what to unset. */
export function scheduleDiff(form: ScheduleForm, config: Record<string, string>): { set: Record<string, string>; unset: string[] } {
  const wanted: Record<string, string> = {
    'snapshots.schedule': (form.every === 'cron' ? form.cron : form.every).trim(),
    'snapshots.expiry': form.expiry.trim(),
    'snapshots.schedule.stopped': form.stopped ? 'true' : '',
  };
  const set: Record<string, string> = {};
  const unset: string[] = [];
  for (const [key, value] of Object.entries(wanted)) {
    if (value && value !== config[key]) {
      set[key] = value;
    } else if (!value && key in config) {
      unset.push(key);
    }
  }
  return { set, unset };
}

type Snapshot = InstanceDetail['snapshots'][number];

/**
 * The instance's Snapshots tab: take one, the schedule, and the list with restore and delete.
 * Each form keeps what was typed until its own save works (`Draft`), and each dialog shows its
 * own refusal. Deleting a snapshot is confirmed; restoring asks for the instance's name, since
 * it discards what the disk holds now.
 */
@Component({
  selector: 'corral-instance-snapshots',
  imports: [FormsModule, ...CORRAL_UI],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'flex flex-col gap-5' },
  template: `
    @let d = detail();
    <section class="flex flex-col gap-3 rounded-panel border border-line bg-surface p-5">
      <h2 class="text-section">{{ t().instance.snapshots.title }}</h2>
      @if (auth.can('operator') && !d.copy_of) {
        <!-- Buttons drop by the label's height (20 px and the field's 6 px gap), so they
             line up with the input and not with the hint under it. -->
        <form ngNativeValidate class="flex flex-wrap items-start gap-2" (ngSubmit)="create()">
          <corral-field [label]="t().instance.snapshots.name" controlId="snapshot-name" [hint]="t().common.nameChars">
            <input corralControl id="snapshot-name" name="snapshot" class="w-64 font-mono" [placeholder]="t().instance.snapshots.namePlaceholder" [(ngModel)]="snapshotName" />
          </corral-field>
          <div class="pt-6.5">
            <button corralButton="primary" type="submit" [busy]="running() === 'snapshot'" [disabled]="!!running() || !snapshotName.trim()">
              {{ running() === 'snapshot' ? t().common.creating : t().instance.snapshots.create }}
            </button>
          </div>
        </form>
        @if (createError()) {
          <corral-alert tone="danger">{{ createError() }}</corral-alert>
        }
      }
      <div class="flex flex-col gap-3 rounded-card border border-line-soft p-4">
        <h3 class="text-small font-semibold">{{ t().instance.snapshots.schedule }}</h3>
        @if (editable()) {
          <form ngNativeValidate class="flex flex-wrap items-start gap-3" (ngSubmit)="saveSchedule()">
            <corral-field [label]="t().instance.snapshots.every" controlId="schedule-every">
              <select corralControl id="schedule-every" name="every" class="w-44" [(ngModel)]="schedule.value.every">
                @for (option of scheduleOptions(); track option.value) { <option [value]="option.value">{{ option.label }}</option> }
              </select>
            </corral-field>
            @if (schedule.value.every === 'cron') {
              <corral-field [label]="t().instance.snapshots.cron" controlId="schedule-cron" [hint]="t().instance.snapshots.cronHint">
                <input corralControl id="schedule-cron" name="cron" class="w-40 font-mono" [(ngModel)]="schedule.value.cron" />
              </corral-field>
            }
            <corral-field [label]="t().instance.snapshots.expiry" controlId="schedule-expiry" [hint]="t().instance.snapshots.expiryHint">
              <input corralControl id="schedule-expiry" name="expiry" class="w-28 font-mono" [(ngModel)]="schedule.value.expiry" />
            </corral-field>
            <label class="flex items-center gap-2 pt-7 text-small">
              <input type="checkbox" name="stopped" [(ngModel)]="schedule.value.stopped" /> {{ t().instance.snapshots.alsoStopped }}
            </label>
            <div class="pt-6.5">
              <button corralButton="primary" type="submit" [busy]="running() === 'schedule'" [disabled]="!!running() || !scheduleChanges()">
                {{ running() === 'schedule' ? t().common.saving : t().common.save }}
              </button>
            </div>
          </form>
          @if (scheduleError()) {
            <corral-alert tone="danger">{{ scheduleError() }}</corral-alert>
          }
        } @else {
          <p class="text-small text-muted">
            {{ d.config['snapshots.schedule'] ? t().instance.snapshots.everyValue(d.config['snapshots.schedule']) : t().instance.snapshots.unscheduled }}{{ d.config['snapshots.expiry'] ? ' · ' + t().instance.snapshots.expireAfter(d.config['snapshots.expiry']) : '' }}{{ d.managed && !d.copy_of ? ' · ' + t().instance.snapshots.inManifest : '' }}
          </p>
        }
      </div>
      <ul class="divide-y divide-line-soft">
        @for (snap of pages.items(); track snap.name) {
          <li class="flex flex-wrap items-center justify-between gap-2 py-2.5">
            <div>
              <span class="font-mono text-small font-medium">{{ snap.name }}</span>
              <p class="text-meta text-muted"><span [title]="absolute(snap.created_at)">{{ when(snap.created_at) }}</span>{{ snap.expires_at ? ' · ' + t().instance.expires(absolute(snap.expires_at)) : '' }}</p>
            </div>
            <div class="flex gap-2">
              @if (auth.can('admin') && !d.copy_of) {
                <button corralButton size="sm" type="button" (click)="askRestore(snap)">{{ t().instance.snapshots.restoreEllipsis }}</button>
              }
              @if (auth.can('operator') && !d.copy_of) {
                <button corralButton="ghost" size="sm" type="button" [disabled]="!!running()" (click)="askDelete(snap)">{{ t().common.deleteEllipsis }}</button>
              }
            </div>
          </li>
        } @empty {
          <li class="py-6 text-center text-small text-muted">{{ t().instance.snapshots.empty }}</li>
        }
      </ul>
      <corral-pager [pages]="pages" [label]="t().instance.snapshots.pages" />
    </section>

    <corral-dialog [heading]="t().instance.dialogs.restore.heading(restoring()?.name ?? '')" [open]="!!restoring()" [busy]="running() === 'restore'" (closed)="restoring.set(null)">
      <p class="text-small">{{ t().instance.dialogs.restore.before }} <span class="font-mono">{{ d.name }}</span> {{ t().instance.dialogs.restore.after }}</p>
      <form ngNativeValidate class="flex flex-col gap-4" (ngSubmit)="restore()">
        <corral-field [label]="t().common.typeToConfirm(d.name)" controlId="confirm-restore">
          <input corralControl id="confirm-restore" name="confirm" class="font-mono" autocomplete="off" [(ngModel)]="typedRestore" />
        </corral-field>
        @if (restoreError()) {
          <corral-alert tone="danger">{{ restoreError() }}</corral-alert>
        }
        <div class="flex justify-end gap-2">
          <button corralButton type="button" [disabled]="running() === 'restore'" (click)="restoring.set(null)">{{ t().common.cancel }}</button>
          <button corralButton="danger" type="submit" [busy]="running() === 'restore'" [disabled]="typedRestore !== d.name || !!running()">
            {{ running() === 'restore' ? t().instance.dialogs.restore.busy : t().instance.dialogs.restore.action }}
          </button>
        </div>
      </form>
    </corral-dialog>

    <corral-dialog [heading]="t().instance.snapshots.deleteHeading(deleting()?.name ?? '')" [open]="!!deleting()" [busy]="running() === 'snapshot-delete'" (closed)="deleting.set(null)">
      @if (deleting(); as snap) {
        <p class="text-small">{{ t().instance.snapshots.deleteWarning(d.name, absolute(snap.created_at)) }}</p>
        @if (deleteError()) {
          <corral-alert tone="danger">{{ deleteError() }}</corral-alert>
        }
        <div class="flex justify-end gap-2">
          <button corralButton type="button" [disabled]="running() === 'snapshot-delete'" (click)="deleting.set(null)">{{ t().common.cancel }}</button>
          <button corralButton="danger" type="button" [busy]="running() === 'snapshot-delete'" [disabled]="!!running()" (click)="remove(snap)">
            {{ running() === 'snapshot-delete' ? t().common.deleting : t().instance.snapshots.deleteAction }}
          </button>
        </div>
      }
    </corral-dialog>
  `,
})
export class InstanceSnapshotsComponent {
  private readonly api = inject(ApiService);
  private readonly actions = inject(InstanceActions);
  protected readonly auth = inject(AuthService);
  protected readonly t = t;

  readonly detail = input.required<InstanceDetail>();
  /** An admin on an unmanaged instance; a stack's schedule stays with its manifest. */
  readonly editable = input(false);

  protected readonly running = this.actions.running;
  protected readonly pages = new Pages(computed(() => this.detail().snapshots));

  protected snapshotName = '';
  protected readonly createError = signal('');

  protected readonly schedule = new Draft<ScheduleForm>(scheduleOf({}));
  protected readonly scheduleError = signal('');
  protected readonly scheduleOptions = computed(() => {
    const o = t().instance.snapshots.options;
    return [
      { value: '', label: o.never }, { value: '@hourly', label: o.hourly },
      { value: '@daily', label: o.daily }, { value: '@weekly', label: o.weekly },
      { value: '@monthly', label: o.monthly }, { value: 'cron', label: o.cron },
    ];
  });

  protected readonly restoring = signal<Snapshot | null>(null);
  protected typedRestore = '';
  protected readonly restoreError = signal('');

  protected readonly deleting = signal<Snapshot | null>(null);
  protected readonly deleteError = signal('');

  constructor() {
    effect(() => {
      const config = this.detail().config;
      untracked(() => this.schedule.read(scheduleOf(config)));
    });
  }

  protected async create(): Promise<void> {
    const snapshot = this.snapshotName.trim();
    const { project, name } = this.detail();
    if (await this.actions.run('snapshot', this.createError,
      () => this.api.snapshotCreate(project, name, snapshot), t().instance.snapshots.created(snapshot))) {
      this.snapshotName = '';
    }
  }

  /** A method, not a computed: ngModel edits the form in place, which no signal sees. */
  protected scheduleChanges(): number {
    const { set, unset } = scheduleDiff(this.schedule.value, this.detail().config);
    return Object.keys(set).length + unset.length;
  }

  protected async saveSchedule(): Promise<void> {
    const { project, name, config } = this.detail();
    const changes = scheduleDiff(this.schedule.value, config);
    if (await this.actions.run('schedule', this.scheduleError,
      () => this.api.instanceConfig(project, name, changes), t().instance.snapshots.scheduleSaved)) {
      this.schedule.saved();
    }
  }

  protected askRestore(snapshot: Snapshot): void {
    this.typedRestore = '';
    this.restoreError.set('');
    this.restoring.set(snapshot);
  }

  protected async restore(): Promise<void> {
    const snapshot = this.restoring();
    if (!snapshot) {
      return;
    }
    const { project, name } = this.detail();
    if (await this.actions.run('restore', this.restoreError,
      () => this.api.snapshotRestore(project, name, snapshot.name, this.typedRestore), t().instance.snapshots.restored(snapshot.name))) {
      this.restoring.set(null);
    }
  }

  protected askDelete(snapshot: Snapshot): void {
    this.deleteError.set('');
    this.deleting.set(snapshot);
  }

  protected async remove(snapshot: Snapshot): Promise<void> {
    const { project, name } = this.detail();
    if (await this.actions.run('snapshot-delete', this.deleteError,
      () => this.api.snapshotDelete(project, name, snapshot.name), t().instance.snapshots.deleted(snapshot.name))) {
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
