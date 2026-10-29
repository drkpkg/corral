import { ChangeDetectionStrategy, Component, input } from '@angular/core';

import { TipComponent } from './tip.component';

/**
 * The single entry point of every screen.
 *
 * The eyebrow is where the machine identity goes (a slug, a container name) so
 * the title can stay in human words — the sans/mono split from the design
 * direction, applied at the top of every page.
 *
 * `tip` is the screen's introduction when it is longer than a line: what the screen is for
 * or where its data comes from, behind an info icon next to the title. `description` stays
 * for the one line that must be read before acting.
 */
@Component({
  selector: 'corral-page-header',
  imports: [TipComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="min-w-0">
      @if (eyebrow()) {
        <p class="font-mono text-meta text-muted">{{ eyebrow() }}</p>
      }
      <div class="flex items-center gap-1">
        <h1 class="text-title text-ink max-sm:text-[1.5rem] max-sm:leading-8" [class.font-mono]="mono()">{{ heading() }}</h1>
        @if (tip()) {
          <corral-tip [text]="tip()" />
        }
      </div>
      @if (description()) {
        <p class="mt-0.5 text-meta text-muted">{{ description() }}</p>
      }
    </div>
    <!-- On a phone the actions take their own row under the title, at full width, so the
         page's main action is a thumb's reach rather than a small button wrapped to a line
         of its own. -->
    <div class="flex shrink-0 items-center gap-2 max-sm:w-full max-sm:[&>a]:flex-1 max-sm:[&>button]:flex-1">
      <ng-content />
    </div>
  `,
  host: {
    class: 'flex flex-wrap items-center justify-between gap-4',
  },
})
export class PageHeaderComponent {
  readonly heading = input.required<string>();
  readonly eyebrow = input<string>('');
  readonly description = input<string>('');
  readonly tip = input<string>('');
  /** A machine name as the title (an instance), set in the mono face. */
  readonly mono = input(false);
}
