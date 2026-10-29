import { ChangeDetectionStrategy, Component, input } from '@angular/core';

/**
 * An empty list: what is missing, and the action that fills it, projected. `hint` is only for
 * a reason the reader could not guess (why a file is not shown), never for what the feature is.
 */
@Component({
  selector: 'corral-empty-state',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <p class="text-section text-ink">{{ heading() }}</p>
    @if (hint()) {
      <p class="mt-1 max-w-prose text-small text-muted">{{ hint() }}</p>
    }
    <div class="mt-3 flex items-center gap-2 empty:hidden">
      <ng-content />
    </div>
  `,
  host: {
    class: 'flex flex-col items-center px-6 py-10 text-center',
  },
})
export class EmptyStateComponent {
  readonly heading = input.required<string>();
  readonly hint = input<string>('');
}
