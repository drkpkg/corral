import { ChangeDetectionStrategy, Component, computed, effect, inject, input, signal, untracked } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Router, RouterLink } from '@angular/router';

import { apiErrorMessage, apiProblems } from '../../core/api-error';
import { AnyPlan } from '../../core/api-types';
import { ApiService } from '../../core/api.service';
import { AuthService } from '../../core/auth.service';
import { t } from '../../core/i18n';
import { formatBytes, formatWhen } from '../../shared/format';
import { CORRAL_UI } from '../../shared/ui';
import { lessThanAsked } from './last-backup';
import { LastBackupComponent } from './last-backup.component';
import { losses } from './losses';
import { isRestoreKind } from './restore-plan';
import { RestorePlanComponent } from './restore-plan.component';

/**
 * A plan, to read before applying (ADR 0005). Apply sends exactly this plan's id: the server
 * recomputes it and refuses if anything it was made from has changed. A restore's plan, and the
 * plan that deletes what a restore kept, have their own body (restore-plan.component.ts).
 *
 * A delete plan first says whether a last backup is taken and to what level, then lists what is
 * gone afterwards and asks for the stack's name, as deleting one unmanaged instance does
 * (docs/design.md, "Confirmation").
 */
@Component({
  selector: 'corral-plan',
  imports: [FormsModule, RouterLink, LastBackupComponent, RestorePlanComponent, ...CORRAL_UI],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    @if (plan(); as head) {
      <corral-page-header [heading]="heading()" [eyebrow]="t().plans.eyebrow(head.id)">
        <corral-status-pill kind="plan" [status]="head.status" />
        <a corralButton="ghost" [routerLink]="['/stacks', head.stack]">{{ t().plans.backToStack }}</a>
      </corral-page-header>

      <corral-card class="mb-4">
        <dl class="grid gap-3 text-small sm:grid-cols-4">
          <div><dt class="text-meta text-muted uppercase">{{ t().plans.stack }}</dt><dd><code>{{ head.stack }}</code></dd></div>
          <div><dt class="text-meta text-muted uppercase">{{ t().plans.member }}</dt><dd><code>{{ head.member || '—' }}</code></dd></div>
          <div><dt class="text-meta text-muted uppercase">{{ t().plans.revision }}</dt><dd><code>{{ revisionLine() }}</code></dd></div>
          <div><dt class="text-meta text-muted uppercase">{{ t().plans.madeBy }}</dt><dd>{{ head.created_by }} · {{ when(head.created_at) }}</dd></div>
        </dl>
      </corral-card>

      @if (restorePlan(); as r) {
        <corral-restore-plan [plan]="r" [canApply]="r.status === 'ready' && auth.can('operator')" [busy]="busy()"
                             [error]="error()" [problems]="problems()" (apply)="apply()" />
        @if (r.status === 'stale') {
          <corral-alert tone="warning" class="mt-4">{{ staleText() }}</corral-alert>
        }
      } @else if (stackPlan(); as p) {
        @if (p.kind === 'delete' && (p.last_backup || p.status === 'ready')) {
          <corral-last-backup class="mb-4" [plan]="p" />
        }
        <corral-card [heading]="t().plans.actions" [padded]="false" class="mb-4">
          @if (p.actions.length === 0) {
            <p class="px-5 py-4 text-small text-ink-soft">{{ noActions() }}</p>
          } @else {
            <ol class="divide-y divide-line">
              @for (action of p.actions; track $index) {
                <li class="flex items-baseline gap-3 px-5 py-2.5"
                    [class.text-danger]="action.summary.trim().startsWith('-')">
                  <span class="w-6 shrink-0 text-right text-meta text-muted">{{ $index + 1 }}</span>
                  <code class="whitespace-pre-wrap">{{ action.summary.trim() }}</code>
                  <span class="ml-auto shrink-0 text-meta text-muted">{{ t().plans.upTo(action.timeout) }}</span>
                </li>
              }
            </ol>
          }
          @for (route of p.routes ?? []; track route.host) {
            <p class="border-t border-line px-5 py-3 text-small text-ink-soft">
              {{ t().plans.route }}: <code>{{ route.url }}</code> → {{ route.service }}
            </p>
          }
          @if (booksLine()) {
            <p class="border-t border-line px-5 py-3 text-small text-ink-soft">{{ t().plans.books(booksLine()) }}</p>
          }
          @for (note of p.notes; track $index) {
            <p class="border-t border-line px-5 py-3 text-small text-muted">{{ t().plans.note(note) }}</p>
          }
        </corral-card>

        @if (p.kind === 'delete' && p.status === 'ready') {
          <corral-card [heading]="t().plans.lost.heading" class="mb-4">
            <ul class="flex flex-col gap-1 text-small">
              @for (loss of lost(); track $index) {
                <li class="text-danger">
                  @switch (loss.kind) {
                    @case ('instance') { {{ t().plans.lost.instance }} <code>{{ loss.name }}</code>{{ t().plans.lost.instanceWith }} }
                    @case ('volume') { {{ t().plans.lost.volume }} <code>{{ loss.name }}</code>{{ t().plans.lost.volumeWith }} }
                    @default { {{ t().plans.lost.route }} <code>{{ loss.name }}</code>{{ t().plans.lost.routeWith }} }
                  }
                </li>
              } @empty {
                <li class="text-ink-soft">{{ t().plans.lost.nothing }}</li>
              }
            </ul>
          </corral-card>
        }

        @if (error()) {
          <corral-alert tone="danger" class="mb-4">
            {{ error() }}
            @for (problem of problems(); track $index) {
              <p><code>{{ problem }}</code></p>
            }
          </corral-alert>
        }

        @if (p.status === 'ready' && auth.can('operator')) {
          @if (p.kind === 'delete') {
            @if (noLastBackup()) {
              <corral-alert tone="warning" class="mb-4">{{ noLastBackup() }}</corral-alert>
            }
            <form ngNativeValidate class="flex flex-wrap items-start gap-3" (ngSubmit)="apply()">
              <corral-field [label]="t().common.typeToConfirm(p.stack)" controlId="confirm-stack">
                <input corralControl id="confirm-stack" name="confirm" class="w-64 font-mono" autocomplete="off" [(ngModel)]="typed" />
              </corral-field>
              <div class="pt-6.5">
                <button corralButton="danger" type="submit" [busy]="busy()" [disabled]="busy() || typed !== p.stack">
                  {{ t().plans.applyDelete }}
                </button>
              </div>
            </form>
          } @else {
            <div class="flex flex-wrap items-center gap-3">
              <button corralButton="primary" type="button" (click)="apply()" [disabled]="busy()">{{ t().plans.applyChanges }}</button>
            </div>
          }
        } @else if (p.status === 'stale') {
          <corral-alert tone="warning">{{ t().plans.stale }}</corral-alert>
        }
      }
    } @else if (error()) {
      <corral-alert tone="danger">{{ error() }}</corral-alert>
    } @else {
      <p class="text-small text-muted">{{ t().common.loading }}</p>
    }
  `,
})
export class PlanPage {
  private readonly api = inject(ApiService);
  private readonly router = inject(Router);
  protected readonly auth = inject(AuthService);

  readonly id = input.required<string>();
  protected readonly plan = signal<AnyPlan | null>(null);
  protected readonly restorePlan = computed(() => {
    const plan = this.plan();
    return plan && isRestoreKind(plan) ? plan : null;
  });
  protected readonly stackPlan = computed(() => {
    const plan = this.plan();
    return plan && !isRestoreKind(plan) ? plan : null;
  });
  protected readonly busy = signal(false);
  protected readonly error = signal('');
  protected readonly problems = signal<string[]>([]);
  protected readonly t = t;
  /** The stack's name, typed to apply a delete plan. */
  protected typed = '';
  protected readonly lost = computed(() => losses(this.stackPlan()?.actions ?? []));
  /** What the last backup lacks, said again beside the field that confirms the delete. */
  protected readonly noLastBackup = computed(() => {
    const last = this.stackPlan()?.last_backup;
    const words = t().plans.last;
    if (!last) {
      return words.unknown;
    }
    if (last.manifest !== 'none' && last.asked !== 'verified' && lessThanAsked(last)) {
      return `${words.asks[last.manifest]} ${words.skips[last.asked]}`;
    }
    return last.state === 'skipped' || last.state === 'none' ? words.noBackup : '';
  });

  protected readonly heading = computed(() => {
    const plan = this.plan();
    switch (plan?.kind) {
      case 'delete':
        return t().plans.headingDelete(plan.stack);
      case 'restore':
        return t().plans.headingRestore(plan.stack);
      case 'restore-clear':
        return t().plans.headingClear(plan.stack);
      default:
        return t().plans.headingApply(plan?.stack ?? '');
    }
  });

  protected readonly revisionLine = computed(() => {
    const plan = this.plan();
    if (!plan) {
      return '';
    }
    if (plan.kind === 'delete') {
      return t().plans.revisionDeleted(plan.from_revision ?? '—');
    }
    if (isRestoreKind(plan)) {
      return String(plan.revision ?? '—');
    }
    return plan.from_revision == null ? t().plans.revisionNew(plan.revision) : `${plan.from_revision} → ${plan.revision}`;
  });

  /** Where a stale plan is made again: a new restore from its backup, the rest from the stack. */
  protected readonly staleText = computed(() => {
    const plan = this.restorePlan();
    if (plan?.kind !== 'restore') {
      return t().plans.stale;
    }
    return plan.continues ? t().plans.restore.staleContinued : t().plans.restore.stale;
  });

  /**
   * Why a plan has no action. A revision that only changes `backups` makes nothing in Incus and
   * still has to be applied: its notes say what it changes.
   */
  protected readonly noActions = computed(() => {
    const plan = this.stackPlan();
    const changes = plan?.kind === 'apply' && plan.notes.length > 0 && plan.revision !== plan.from_revision;
    return changes ? t().plans.onlyNotes(plan.revision ?? '—') : t().plans.noChanges;
  });

  protected readonly booksLine = computed(() =>
    Object.entries(this.stackPlan()?.books ?? {})
      .map(([pool, amount]) => t().plans.booksIn(formatBytes(amount), pool))
      .join(', '),
  );

  constructor() {
    // Another last backup is another plan, and the route keeps this page when it goes to it.
    effect(() => {
      const id = this.id();
      untracked(() => void this.load(id));
    });
  }

  private async load(id: string): Promise<void> {
    this.plan.set(null);
    this.error.set('');
    this.problems.set([]);
    this.typed = '';
    try {
      const plan = await this.api.getPlan(id);
      if (id === this.id()) {
        this.plan.set(plan);
      }
    } catch (error) {
      if (id === this.id()) {
        this.error.set(apiErrorMessage(error, t().plans.readFailed));
      }
    }
  }

  protected async apply(): Promise<void> {
    const plan = this.plan();
    if (plan?.kind === 'delete' && this.typed !== plan.stack) {
      return;
    }
    this.busy.set(true);
    this.error.set('');
    this.problems.set([]);
    try {
      const operation = await this.api.apply(this.id());
      await this.router.navigate(['/operations', operation.id]);
    } catch (error) {
      this.error.set(apiErrorMessage(error, t().plans.applyFailed));
      this.problems.set(apiProblems(error));
      this.plan.set(await this.api.getPlan(this.id()).catch(() => this.plan()));
    } finally {
      this.busy.set(false);
    }
  }

  protected when(iso: string | null): string {
    return formatWhen(iso);
  }
}
