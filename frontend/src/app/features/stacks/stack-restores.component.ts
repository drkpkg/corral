import { ChangeDetectionStrategy, Component, DestroyRef, OnInit, computed, inject, input, output, signal } from '@angular/core';
import { Router, RouterLink } from '@angular/router';

import { apiErrorMessage, apiProblems } from '../../core/api-error';
import { AnyPlan, StackRestore } from '../../core/api-types';
import { ApiService } from '../../core/api.service';
import { AuthService } from '../../core/auth.service';
import { t } from '../../core/i18n';
import { Polled } from '../../core/polled';
import { formatAbsolute, formatBytes, formatWhen } from '../../shared/format';
import { CORRAL_UI, Pages } from '../../shared/ui';
import { RestoreEntry, hasContent, restoreEntries, running } from './stack-restores';

/**
 * A stack's restores and the volumes they left in Incus: the ones each replaced, kept until an
 * operator deletes them, and the ones an unfinished restore imported (ADR 0020, "Restore").
 * Continuing a restore and deleting its volumes each make a plan and open it.
 */
@Component({
  selector: 'corral-stack-restores',
  imports: [RouterLink, ...CORRAL_UI],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'block rounded-panel border border-line bg-surface', '[class.hidden]': '!shown()' },
  template: `
    @if (shown()) {
      <header class="flex flex-wrap items-center justify-between gap-3 border-b border-line-soft px-5 py-3.5">
        <div class="flex items-center gap-1">
          <h2 class="text-section">{{ t().stacks.restores.title }}</h2>
          <corral-tip [text]="t().stacks.restores.tip" />
        </div>
      </header>
      <div class="flex flex-col items-start gap-2 px-5 py-3 text-small empty:hidden">
        @if (feed.error()) {
          <corral-alert tone="danger">{{ feed.error() }}</corral-alert>
        }
        @if (feed.view()?.incus === 'unknown') {
          <corral-alert tone="warning" [heading]="t().stacks.restores.incusUnknown">
            <span>{{ feed.view()?.reason }}</span>
          </corral-alert>
        }
      </div>
      <ul class="divide-y divide-line">
        @for (entry of pages.items(); track entry.id) {
          <li class="flex flex-col gap-2 py-3.5">
            <div class="flex flex-wrap items-center justify-between gap-2 px-5">
              @if (entry.restore; as restore) {
                <div class="flex flex-col">
                  <span class="text-small">
                    <time [attr.datetime]="restore.created_at" [title]="absolute(restore.created_at)">{{ when(restore.created_at) }}</time>
                    · {{ backupLabel(restore) }}
                  </span>
                  <span class="text-meta text-muted">
                    {{ restore.created_by }}
                    @if (restore.operation !== null) {
                      · <a [routerLink]="['/operations', restore.operation]" class="text-accent hover:underline">{{ t().stacks.restores.operation(restore.operation) }}</a>
                    }
                  </span>
                </div>
              } @else {
                <span class="text-small">{{ t().stacks.restores.unrecorded(entry.id) }}</span>
              }
              <div class="flex flex-wrap items-center gap-2">
                @if (entry.restore; as restore) {
                  <corral-status-pill kind="restore" [status]="restore.status" />
                }
                @if (auth.can('operator')) {
                  @if (entry.restore?.continuable) {
                    <button corralButton="primary" size="sm" type="button" [busy]="planning() === 'continue:' + entry.id"
                            [disabled]="!!planning()" (click)="plan('continue', entry)">
                      {{ planning() === 'continue:' + entry.id ? t().stacks.restores.planning : t().stacks.restores.continue }}
                    </button>
                  }
                  @if (discardable(entry)) {
                    <button corralButton="ghost" size="sm" type="button" [busy]="planning() === 'discard:' + entry.id"
                            [disabled]="!!planning()" (click)="plan('discard', entry)">
                      {{ planning() === 'discard:' + entry.id ? t().stacks.restores.planning : t().stacks.restores.discard }}
                    </button>
                  }
                }
              </div>
            </div>
            @if (entry.restore?.error; as failure) {
              <p class="px-5 text-small text-danger">{{ failure }}</p>
            }
            @if (refused(); as refusal) {
              @if (refusal.id === entry.id) {
                <corral-alert tone="danger" class="mx-5">
                  <span>{{ refusal.message }}</span>
                  @for (problem of refusal.problems; track $index) {
                    <p class="basis-full"><code>{{ problem }}</code></p>
                  }
                </corral-alert>
              }
            }
            @if (entry.rows.length) {
              <div class="overflow-x-auto">
                <table corralTable [dense]="true" class="table-fixed">
                  <thead>
                    <tr corralTr>
                      <th corralTh>{{ t().stacks.restores.volume }}</th>
                      <th corralTh>{{ t().stacks.restores.what }}</th>
                      <th corralTh>{{ t().stacks.restores.incusName }}</th>
                      <th corralTh class="text-right">{{ t().stacks.restores.size }}</th>
                      <th corralTh class="text-right">{{ t().stacks.restores.used }}</th>
                    </tr>
                  </thead>
                  <tbody>
                    @for (row of entry.rows; track $index) {
                      <tr corralTr>
                        <td corralTd class="font-mono font-medium">{{ row.role }}</td>
                        @if (row.volume; as volume) {
                          <td corralTd>{{ kindLabel(row.kind) }}</td>
                          <td corralTd class="font-mono">{{ volume.name }}</td>
                          <td corralTd class="text-right">{{ volume.size ?? '—' }}</td>
                          <td corralTd class="text-right">{{ bytes(volume.used) }}</td>
                        } @else {
                          <td corralTd colspan="4" class="text-muted">{{ row.state === 'gone' ? t().stacks.restores.gone : t().common.noData }}</td>
                        }
                      </tr>
                    }
                  </tbody>
                </table>
              </div>
            }
          </li>
        }
      </ul>
      <corral-pager [pages]="pages" [label]="t().stacks.restores.pages" />
    }
  `,
})
export class StackRestoresComponent implements OnInit {
  private readonly api = inject(ApiService);
  private readonly router = inject(Router);
  protected readonly auth = inject(AuthService);
  protected readonly t = t;

  readonly stack = input.required<string>();
  /** A restore finished: the stack's status and last operation are others now. */
  readonly changed = output<void>();

  protected readonly feed = new Polled(
    () => this.api.stackRestores(this.stack()),
    running,
    () => t().stacks.restores.readFailed,
    () => this.changed.emit(),
  );
  protected readonly shown = computed(() => hasContent(this.feed.view()) || !!this.feed.error());
  private readonly entries = computed(() => {
    const view = this.feed.view();
    return view ? restoreEntries(view) : [];
  });
  protected readonly pages = new Pages(this.entries);
  /** `continue:<id>` or `discard:<id>` while that plan is being made. */
  protected readonly planning = signal('');
  /** The plan the server would not make, shown at the restore it was asked for. */
  protected readonly refused = signal<{ id: string; message: string; problems: string[] } | null>(null);

  constructor() {
    inject(DestroyRef).onDestroy(() => this.feed.stop());
  }

  ngOnInit(): void {
    void this.feed.reload();
  }

  reload(): Promise<void> {
    return this.feed.reload();
  }

  /** Volumes without a record can only be offered: the server says whether they can go. */
  protected discardable(entry: RestoreEntry): boolean {
    return entry.restore ? entry.restore.discardable : true;
  }

  protected async plan(kind: 'continue' | 'discard', entry: RestoreEntry): Promise<void> {
    const stack = this.stack();
    this.planning.set(`${kind}:${entry.id}`);
    this.refused.set(null);
    try {
      const plan: AnyPlan = kind === 'continue'
        ? await this.api.restorePlan(stack, { continue: entry.id })
        : await this.api.restoreClearPlan(stack, entry.id);
      await this.router.navigate(['/plans', plan.id]);
    } catch (error) {
      this.refused.set({
        id: entry.id,
        message: apiErrorMessage(error, t().stacks.restores.planFailed),
        problems: apiProblems(error),
      });
    } finally {
      this.planning.set('');
    }
  }

  protected backupLabel(restore: StackRestore): string {
    const words = t().stacks.restores;
    return restore.backup ? words.fromBackup(restore.backup.stack, formatWhen(restore.backup.created_at)) : words.backupGone;
  }

  protected kindLabel(kind: string | null): string {
    return (t().stacks.restores.kinds as Record<string, string>)[kind ?? ''] ?? kind ?? '';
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
