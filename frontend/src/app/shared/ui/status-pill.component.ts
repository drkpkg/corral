import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';

import { Messages, t } from '../../core/i18n';

/** The six status families of docs/design.md ("Estados de dominio"). */
export type Tone = 'success' | 'warning' | 'danger' | 'info' | 'neutral' | 'unknown';
/** Each state also has its own icon shape, so it reads without colour. */
export type Shape = 'dot' | 'square' | 'pause' | 'spin' | 'cross' | 'triangle' | 'ring' | 'check';

interface Presentation {
  readonly tone: Tone;
  readonly label: string;
  readonly shape: Shape;
}

type Look = readonly [Tone, Shape];

/**
 * One visible label per technical state (core/i18n/messages/status.ts), with a semantic colour
 * and an icon shape (docs/design.md). `unknown` ("Sin datos": corral got no answer) never shares
 * a colour or a shape with an error or with "stopped" (ADR 0005).
 */
const LOOKS: { [K in keyof Messages['status']]: { [S in keyof Messages['status'][K]]: Look } } = {
  instance: {
    running: ['success', 'dot'], stopped: ['neutral', 'square'], frozen: ['info', 'pause'],
    starting: ['info', 'spin'], stopping: ['info', 'spin'], freezing: ['info', 'spin'],
    thawed: ['success', 'dot'], migrating: ['info', 'spin'], restarting: ['info', 'spin'],
    error: ['danger', 'cross'], unknown: ['unknown', 'ring'],
  },
  member: {
    online: ['success', 'dot'], evacuated: ['info', 'pause'], degraded: ['warning', 'triangle'],
    offline: ['danger', 'cross'], unknown: ['unknown', 'ring'],
  },
  stack: {
    new: ['neutral', 'square'], applying: ['info', 'spin'], active: ['success', 'dot'],
    failed: ['danger', 'cross'], unknown: ['unknown', 'ring'], deleting: ['info', 'spin'],
    deleted: ['neutral', 'square'], restoring: ['info', 'spin'],
  },
  operation: {
    pending: ['neutral', 'square'], running: ['info', 'spin'], completed: ['success', 'check'],
    failed: ['danger', 'cross'], unknown: ['unknown', 'ring'],
  },
  step: {
    pending: ['neutral', 'square'], running: ['info', 'spin'], succeeded: ['success', 'check'],
    failed: ['danger', 'cross'], unknown: ['unknown', 'ring'], skipped: ['neutral', 'square'],
  },
  plan: { ready: ['info', 'pause'], applied: ['success', 'check'], stale: ['neutral', 'square'] },
  backup: {
    running: ['info', 'spin'], stored: ['info', 'dot'], readable: ['success', 'dot'],
    verified: ['success', 'check'], failed: ['danger', 'cross'], unknown: ['unknown', 'ring'], deleting: ['info', 'spin'],
    'delete-failed': ['danger', 'cross'],
  },
  schedule: {
    scheduled: ['neutral', 'dot'], running: ['info', 'spin'], waiting: ['neutral', 'pause'],
    failed: ['danger', 'cross'], 'not-started': ['danger', 'triangle'], unreadable: ['danger', 'triangle'],
    unverified: ['danger', 'triangle'], 'copy-left': ['warning', 'triangle'],
  },
  run: { completed: ['success', 'check'], failed: ['danger', 'cross'], missed: ['danger', 'triangle'] },
  restore: {
    running: ['info', 'spin'], completed: ['success', 'check'], failed: ['danger', 'cross'],
    unknown: ['unknown', 'ring'],
  },
};

const TONE_CLASSES: Record<Tone, string> = {
  success: 'border-success-border bg-success-bg text-success',
  warning: 'border-warning-border bg-warning-bg text-warning',
  danger: 'border-danger-border bg-danger-bg text-danger',
  info: 'border-info-border bg-info-bg text-info',
  neutral: 'border-neutral-border bg-neutral-bg text-neutral',
  unknown: 'border-dashed border-unknown-border bg-unknown-bg text-unknown',
};

export function present(kind: string, status: string | null | undefined): Presentation {
  const raw = (status ?? '').toLowerCase() || 'unknown';
  const looks = (LOOKS as Record<string, Record<string, Look>>)[kind];
  const labels = (t().status as Record<string, Record<string, string>>)[kind];
  const look = looks?.[raw];
  if (look) {
    return { tone: look[0], label: labels[raw], shape: look[1] };
  }
  if (raw === 'unknown') {
    return { tone: 'unknown', label: t().common.noData, shape: 'ring' };
  }
  // A status the panel was not taught shows its raw value, so a new backend state is noticed
  // instead of being dressed up as a familiar one.
  return { tone: 'neutral', label: raw, shape: 'square' };
}

/**   <corral-status-pill kind="instance" [status]="instance.status" />  */
@Component({
  selector: 'corral-status-pill',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <span [class]="classes()">
      <svg viewBox="0 0 10 10" class="size-2.5 shrink-0" aria-hidden="true">
        @switch (presentation().shape) {
          @case ('dot') { <circle cx="5" cy="5" r="4" class="fill-current" /> }
          @case ('square') { <rect x="1.5" y="1.5" width="7" height="7" rx="1" class="fill-current" /> }
          @case ('pause') { <path d="M3 2v6M7 2v6" class="stroke-current" stroke-width="2" stroke-linecap="round" /> }
          @case ('spin') { <path d="M5 1a4 4 0 1 1-4 4" class="corral-spin fill-none stroke-current" stroke-width="1.8" stroke-linecap="round" /> }
          @case ('cross') { <path d="M2 2l6 6M8 2l-6 6" class="stroke-current" stroke-width="1.8" stroke-linecap="round" /> }
          @case ('triangle') { <path d="M5 1.2L9 8.5H1z" class="fill-current" /> }
          @case ('check') { <path d="M1.5 5.2l2.3 2.3 4.7-5" class="fill-none stroke-current" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" /> }
          @default { <circle cx="5" cy="5" r="3.6" class="fill-none stroke-current" stroke-width="1.2" /> }
        }
      </svg>
      {{ presentation().label }}
    </span>
  `,
})
export class StatusPillComponent {
  readonly status = input.required<string | null | undefined>();
  readonly kind = input<string>('instance');

  protected readonly presentation = computed(() => present(this.kind(), this.status()));

  protected readonly classes = computed(
    () =>
      'inline-flex h-6 items-center gap-1.5 rounded-control border px-2 text-meta font-medium ' +
      'whitespace-nowrap ' +
      TONE_CLASSES[this.presentation().tone],
  );
}
