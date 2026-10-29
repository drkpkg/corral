import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';

export type AlertTone = 'info' | 'success' | 'warning' | 'danger';

const TONES: Record<AlertTone, string> = {
  info: 'border-info-border bg-info-bg text-info',
  success: 'border-success-border bg-success-bg text-success',
  warning: 'border-warning-border bg-warning-bg text-warning',
  danger: 'border-danger-border bg-danger-bg text-danger',
};

/**
 * An alert (docs/design.md): info, success and warning are `role="status"`; danger is
 * `role="alert"` and stays until it is resolved. Actions go in the projected content.
 */
@Component({
  selector: 'corral-alert',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <svg viewBox="0 0 16 16" class="mt-0.5 size-4 shrink-0" aria-hidden="true">
      @switch (tone()) {
        @case ('success') { <path d="M3 8.5l3 3 7-7" class="fill-none stroke-current" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" /> }
        @case ('warning') { <path d="M8 1.5l7 12.5H1z" class="fill-none stroke-current" stroke-width="1.5" stroke-linejoin="round" /><path d="M8 6v3.5M8 11.6v.1" class="stroke-current" stroke-width="1.6" stroke-linecap="round" /> }
        @case ('danger') { <circle cx="8" cy="8" r="6.5" class="fill-none stroke-current" stroke-width="1.5" /><path d="M5.5 5.5l5 5M10.5 5.5l-5 5" class="stroke-current" stroke-width="1.5" stroke-linecap="round" /> }
        @default { <circle cx="8" cy="8" r="6.5" class="fill-none stroke-current" stroke-width="1.5" /><path d="M8 7v4.5M8 4.6v.1" class="stroke-current" stroke-width="1.6" stroke-linecap="round" /> }
      }
    </svg>
    <div class="flex min-w-0 flex-1 flex-wrap items-center gap-x-3 gap-y-1">
      @if (heading()) {
        <strong class="font-semibold">{{ heading() }}</strong>
      }
      <ng-content />
    </div>
  `,
  host: {
    '[class]': 'classes()',
    '[attr.role]': "tone() === 'danger' ? 'alert' : 'status'",
  },
})
export class AlertComponent {
  readonly tone = input<AlertTone>('info');
  readonly heading = input<string>('');

  protected readonly classes = computed(
    () => `flex items-start gap-2.5 rounded-card border px-3.5 py-2.5 text-small ${TONES[this.tone()]}`,
  );
}
