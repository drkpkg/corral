import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';
import { RouterLink } from '@angular/router';

import { ScheduledRun, StackCopy, StackSchedule } from '../../core/api-types';
import { t } from '../../core/i18n';
import { firstLine, formatAbsolute, formatInZone } from '../../shared/format';
import { CORRAL_UI } from '../../shared/ui';
import { commandLine, retentionLine, shownAttention, shownWaiting } from './schedule';

/**
 * A stack's `backups` as its applied revision declares them, with what is wrong, what is due next
 * and its last runs (ADR 0020, "Schedule and retention"). It shows; the manifest is where it
 * changes. Every time is in the zone of corral's host, the one its schedules are written in.
 */
@Component({
  selector: 'corral-backup-schedule',
  imports: [RouterLink, ...CORRAL_UI],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'block' },
  template: `
    @let s = schedule();
    <corral-card [heading]="t().backups.schedule.title" [tip]="t().backups.schedule.tip" [padded]="false">
      <div class="flex flex-col gap-4 px-5 py-4">
        @if (attention(); as attention) {
          <corral-alert [tone]="attention.kind === 'copy-left' ? 'warning' : 'danger'" [heading]="t().backups.schedule.attention[attention.kind]">
            <span class="min-w-0 break-words">{{ firstLine(attention.reason) }}</span>
            @if (attention.operation !== null) {
              <a [routerLink]="['/operations', attention.operation]" class="underline">{{ t().backups.schedule.seeOperation(attention.operation) }}</a>
            }
          </corral-alert>
        }
        @if (s.running; as running) {
          <corral-alert tone="info">
            <span>{{ t().backups.schedule.running }}</span>
            <a [routerLink]="['/operations', running.operation]" class="underline">{{ t().backups.schedule.seeOperation(running.operation) }}</a>
          </corral-alert>
        }
        @if (waiting(); as due) {
          <corral-alert [tone]="due.refused ? 'warning' : 'info'">
            <span>{{ due.refused ? t().backups.schedule.refused(at(due.due_at)) : t().backups.schedule.waiting(at(due.due_at)) }}</span>
            @if (due.reason) {
              <span class="min-w-0 break-words">{{ firstLine(due.reason) }}</span>
            }
            @if (due.operation !== null) {
              <a [routerLink]="['/operations', due.operation]" class="underline">{{ t().backups.schedule.seeOperation(due.operation) }}</a>
            }
          </corral-alert>
        }

        @if (s.verify.level === 'verified' && s.verify.blocked.length) {
          <corral-alert tone="warning" [heading]="t().backups.schedule.blocked">
            @for (reason of s.verify.blocked; track $index) {
              <p class="basis-full break-words">{{ reason }}</p>
            }
          </corral-alert>
        }

        <dl class="grid gap-4 text-small sm:grid-cols-2 lg:grid-cols-3">
          <div>
            <dt class="flex h-5 items-center text-meta text-muted uppercase">{{ t().backups.schedule.when }}</dt>
            <dd class="flex flex-col items-start">
              <code>{{ s.schedule }}</code>
              @if (s.next_at) {
                <time class="text-muted" [attr.datetime]="s.next_at" [title]="absolute(s.next_at)">{{ t().backups.schedule.next(at(s.next_at)) }}</time>
              }
            </dd>
          </div>
          <div><dt class="flex h-5 items-center text-meta text-muted uppercase">{{ t().backups.schedule.target }}</dt><dd><code>{{ s.target }}</code></dd></div>
          <div>
            <dt class="flex h-5 items-center text-meta text-muted uppercase">{{ t().backups.schedule.retention }}<corral-tip [text]="t().backups.schedule.retentionTip" /></dt>
            <dd>{{ retention() }}</dd>
          </div>
          <div>
            <dt class="flex h-5 items-center text-meta text-muted uppercase">{{ t().backups.schedule.check }}<corral-tip [text]="t().backups.schedule.checkTip" /></dt>
            <dd class="flex flex-col items-start gap-1">
              <code>{{ s.check.schedule }}</code>
              <span class="text-muted">{{ t().backups.schedule.levels[s.verify.blocked.length ? 'readable' : s.verify.level] }}</span>
              @if (s.check.next_at; as next) {
                <time class="text-muted" [attr.datetime]="next" [title]="absolute(next)">{{ t().backups.schedule.next(at(next)) }}</time>
              }
              @if (s.check.last; as last) {
                <span class="flex flex-wrap items-center gap-2 text-muted">{{ t().backups.schedule.last(at(last.due_at)) }}<corral-status-pill kind="run" [status]="last.status" /></span>
                @if (last.reason && last.status !== 'completed') {
                  <span class="break-words text-danger">{{ firstLine(last.reason) }}</span>
                }
              } @else {
                <span class="text-muted">{{ t().backups.schedule.never }}</span>
              }
            </dd>
          </div>
          <div>
            <dt class="flex h-5 items-center text-meta text-muted uppercase">{{ t().backups.schedule.prune }}<corral-tip [text]="t().backups.schedule.pruneTip" /></dt>
            <dd class="flex flex-col items-start gap-1">
              @if (s.prune.next_at; as next) {
                <time class="text-muted" [attr.datetime]="next" [title]="absolute(next)">{{ t().backups.schedule.next(at(next)) }}</time>
              }
              @if (s.prune.last; as last) {
                <span class="flex flex-wrap items-center gap-2 text-muted">{{ t().backups.schedule.last(at(last.due_at)) }}<corral-status-pill kind="run" [status]="last.status" /></span>
                @if (last.reason && last.status !== 'completed') {
                  <span class="break-words text-danger">{{ firstLine(last.reason) }}</span>
                }
              } @else {
                <span class="text-muted">{{ t().backups.schedule.never }}</span>
              }
            </dd>
          </div>
          <div>
            <dt class="flex h-5 items-center text-meta text-muted uppercase">{{ t().backups.schedule.beforeDelete }}</dt>
            <dd>{{ s.verify.before_delete ? t().backups.schedule.beforeDeleteOn : t().backups.schedule.beforeDeleteOff }}</dd>
          </div>
          @if (s.pre.length) {
            <div class="sm:col-span-2 lg:col-span-3">
              <dt class="flex h-5 items-center text-meta text-muted uppercase">{{ t().backups.schedule.pre }}</dt>
              <dd>
                <ol class="flex flex-col gap-1">
                  @for (command of s.pre; track $index) {
                    <li>
                      <code class="break-all">{{ commandLine(command.exec) }}</code>
                      <span class="text-muted"> {{ t().backups.schedule.preIn(command.service) }}, {{ t().backups.schedule.preUpTo(command.timeout) }}</span>
                    </li>
                  }
                </ol>
              </dd>
            </div>
          }
        </dl>
      </div>

      <h3 class="border-y border-line bg-sunken px-5 py-2 text-meta font-medium text-muted uppercase">{{ t().backups.schedule.runs }}</h3>
      @if (runs().length) {
        <div class="overflow-x-auto">
          <table corralTable [dense]="true">
            <thead>
              <tr corralTr>
                <th corralTh>{{ t().backups.schedule.due }}</th>
                <th corralTh>{{ t().backups.schedule.status }}</th>
                <th corralTh>{{ t().backups.schedule.detail }}</th>
                <th corralTh>{{ t().backups.schedule.operation }}</th>
              </tr>
            </thead>
            <tbody>
              @for (run of runs(); track run.due_at) {
                <tr corralTr>
                  <td corralTd><time [attr.datetime]="run.due_at" [title]="absolute(run.due_at)">{{ at(run.due_at) }}</time></td>
                  <td corralTd><corral-status-pill kind="run" [status]="run.status" /></td>
                  <td corralTd><span class="block max-w-120 break-words whitespace-normal">{{ firstLine(run.reason) || '—' }}</span></td>
                  <td corralTd>
                    @if (run.operation !== null) {
                      <a [routerLink]="['/operations', run.operation]" class="font-mono text-accent hover:underline">{{ run.operation }}</a>
                    }
                  </td>
                </tr>
              }
            </tbody>
          </table>
        </div>
      } @else {
        <p class="px-5 py-4 text-small text-muted">{{ t().backups.schedule.noRuns }}</p>
      }
    </corral-card>
  `,
})
export class BackupScheduleComponent {
  protected readonly t = t;
  protected readonly firstLine = firstLine;
  protected readonly commandLine = commandLine;

  readonly schedule = input.required<StackSchedule>();
  readonly runs = input<ScheduledRun[]>([]);
  /** The stack's temporary copy, which the page shows apart. */
  readonly copy = input<StackCopy | null>(null);

  protected readonly attention = computed(() => shownAttention(this.schedule(), this.copy()));
  protected readonly waiting = computed(() => shownWaiting(this.schedule()));
  protected readonly retention = computed(() => retentionLine(this.schedule().retention));

  protected at(when: string): string {
    return formatInZone(when, this.schedule().time_zone);
  }

  protected absolute(when: string): string {
    return formatAbsolute(when);
  }
}
