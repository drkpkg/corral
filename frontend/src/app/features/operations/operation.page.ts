import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  computed,
  inject,
  input,
  signal,
} from '@angular/core';
import { RouterLink } from '@angular/router';

import { apiErrorMessage } from '../../core/api-error';
import { Operation } from '../../core/api-types';
import { ApiService } from '../../core/api.service';
import { AuthService } from '../../core/auth.service';
import { t } from '../../core/i18n';
import { formatDuration, formatWhen } from '../../shared/format';
import { CORRAL_UI } from '../../shared/ui';

const OPEN = new Set(['pending', 'running']);
const POLL_MS = 1500;

/**
 * An operation and its steps, followed until it settles. Until live progress over Socket.IO
 * (PLAN 5.1), it asks every 1.5 s, as the CLI does.
 */
@Component({
  selector: 'corral-operation',
  imports: [RouterLink, ...CORRAL_UI],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    @if (operation(); as op) {
      <corral-page-header [heading]="t().operations.heading(op.id)"
                          [eyebrow]="op.kind === 'delete' ? t().operations.eyebrowDelete(op.stack ?? '') : t().operations.eyebrowApply(op.stack ?? '')">
        <corral-status-pill kind="operation" [status]="op.status" />
        @if (op.stack && op.status !== 'completed') {
          <a corralButton="ghost" [routerLink]="['/stacks', op.stack]">{{ t().operations.goToStack }}</a>
        } @else if (op.stack && op.kind === 'apply') {
          <a corralButton [routerLink]="['/stacks', op.stack]">{{ t().operations.goToStack }}</a>
        }
      </corral-page-header>

      <p class="mb-4 text-small text-muted">
        {{ t().operations.madeBy(op.created_by) }} · {{ when(op.created_at) }}
        @if (op.finished_at) { · {{ t().operations.finished(when(op.finished_at)) }} }
      </p>

      <section class="flex flex-col gap-2 rounded-panel border border-line bg-surface p-5" [attr.aria-label]="t().operations.progress">
        <span class="text-small text-ink-soft">{{ progressLabel() }}</span>
        <div class="h-2 overflow-hidden rounded-full bg-sunken" role="progressbar" aria-valuemin="0" aria-valuemax="100"
             [attr.aria-valuenow]="progress()" [attr.aria-label]="t().operations.progressOf(op.id)">
          <div class="h-full transition-[width] duration-200" [class]="op.status === 'failed' ? 'bg-danger' : op.status === 'completed' ? 'bg-success' : 'bg-info'"
               [style.width.%]="progress()"></div>
        </div>
        @if (currentStep(); as step) {
          <span class="text-small text-muted">{{ t().operations.now(step) }}</span>
        }
      </section>

      <corral-card [padded]="false" class="mb-4">
        <ol class="divide-y divide-line">
          @for (step of op.steps; track step.position) {
            <li class="px-5 py-3">
              <div class="flex flex-wrap items-baseline gap-3">
                <span class="w-6 shrink-0 text-right text-meta text-muted">{{ step.position + 1 }}</span>
                <code class="whitespace-pre-wrap">{{ step.summary.trim() }}</code>
                <span class="ml-auto flex items-center gap-2">
                  <span class="text-meta text-muted">{{ duration(step.started_at, step.finished_at) }}</span>
                  <corral-status-pill kind="step" [status]="step.status" />
                </span>
              </div>
              @if (step.detail && step.status !== 'succeeded') {
                <p class="mt-1 pl-9 text-small"
                   [class.text-danger]="step.status === 'failed'"
                   [class.text-unknown]="step.status === 'unknown'"
                   [class.text-muted]="step.status === 'skipped'">{{ step.detail }}</p>
              } @else if (step.detail) {
                <p class="mt-1 pl-9 text-meta text-muted">{{ step.detail }}</p>
              }
            </li>
          }
        </ol>
      </corral-card>

      @if (op.error) {
        <corral-alert [tone]="op.status === 'failed' ? 'danger' : 'warning'" [heading]="op.status === 'failed' ? t().operations.failed : t().operations.unknownResult">
          <span>{{ op.error }}</span>
        </corral-alert>
      }
      @if (op.status === 'unknown') {
        <p class="mb-4 text-small text-ink-soft">
          {{ t().operations.unknownExplained }}
        </p>
      }
      @if (open() && auth.can('operator')) {
        <div class="flex flex-wrap items-center gap-2">
          <button corralButton size="sm" type="button" (click)="resume()" [disabled]="busy()">{{ t().operations.resume }}</button>
          <span class="text-meta text-muted">{{ t().operations.resumeHint }}</span>
        </div>
      }
      @if (error()) {
        <p class="mt-3 text-small text-danger">{{ error() }}</p>
      }
    } @else if (error()) {
      <corral-alert tone="danger">{{ error() }}</corral-alert>
    } @else {
      <p class="text-small text-muted">{{ t().common.loading }}</p>
    }
  `,
})
export class OperationPage {
  private readonly api = inject(ApiService);
  protected readonly auth = inject(AuthService);

  readonly id = input.required<string>();
  protected readonly operation = signal<Operation | null>(null);
  protected readonly error = signal('');
  protected readonly busy = signal(false);
  protected readonly t = t;
  protected readonly open = computed(() => OPEN.has(this.operation()?.status ?? ''));
  protected readonly progress = computed(() => {
    const steps = this.operation()?.steps ?? [];
    if (!steps.length) {
      return this.operation()?.status === 'completed' ? 100 : 0;
    }
    const done = steps.filter((s) => s.status === 'succeeded').length;
    return Math.round((done / steps.length) * 100);
  });
  protected readonly progressLabel = computed(() => {
    const steps = this.operation()?.steps ?? [];
    const done = steps.filter((s) => s.status === 'succeeded').length;
    return t().operations.progressLabel(done, steps.length, this.progress());
  });
  protected readonly currentStep = computed(
    () => this.operation()?.steps?.find((s) => s.status === 'running')?.summary.trim() ?? '',
  );
  private timer: ReturnType<typeof setTimeout> | null = null;

  constructor() {
    inject(DestroyRef).onDestroy(() => this.stop());
  }

  ngOnInit(): void {
    void this.poll();
  }

  private stop(): void {
    if (this.timer) {
      clearTimeout(this.timer);
      this.timer = null;
    }
  }

  private async poll(): Promise<void> {
    try {
      this.operation.set(await this.api.operation(Number(this.id())));
      this.error.set('');
    } catch (error) {
      this.error.set(apiErrorMessage(error, t().operations.readFailed));
    }
    if (this.open() || !this.operation()) {
      this.timer = setTimeout(() => void this.poll(), POLL_MS);
    }
  }

  protected async resume(): Promise<void> {
    this.busy.set(true);
    this.error.set('');
    try {
      this.operation.set(await this.api.resume(Number(this.id())));
      this.stop();
      void this.poll();
    } catch (error) {
      this.error.set(apiErrorMessage(error, t().operations.resumeFailed));
    } finally {
      this.busy.set(false);
    }
  }

  protected when(iso: string | null): string {
    return formatWhen(iso);
  }

  protected duration(start: string | null, end: string | null): string {
    return formatDuration(start, end);
  }
}
