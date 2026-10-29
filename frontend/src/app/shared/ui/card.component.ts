import { ChangeDetectionStrategy, Component, input } from '@angular/core';

import { TipComponent } from './tip.component';

/**
 * The panel's one container.
 *
 * Elevation comes from the hairline, not a drop shadow (the "Shape and depth" note in
 * src/styles.css). `heading` is optional because
 * plenty of cards are just a bounded surface; when it is set the header carries
 * its own divider so content can sit flush against it.
 */
@Component({
  selector: 'corral-card',
  imports: [TipComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    @if (heading()) {
      <header class="flex items-center justify-between gap-4 border-b border-line-soft px-5 py-3.5">
        <div class="flex items-center gap-1">
          <h2 class="text-section text-ink">{{ heading() }}</h2>
          @if (tip()) {
            <corral-tip [text]="tip()" />
          }
        </div>
        <ng-content select="[card-actions]" />
      </header>
    }
    <div [class]="bodyClasses()">
      <ng-content />
    </div>
  `,
  host: {
    class: 'block rounded-panel border border-line bg-surface',
  },
})
export class CardComponent {
  readonly heading = input<string>('');
  /** What the card shows or where it comes from, behind an info icon beside the heading. */
  readonly tip = input<string>('');
  /** Turn off when the card holds a table or list that should reach the edges. */
  readonly padded = input(true);

  protected bodyClasses() {
    return this.padded() ? 'px-5 py-4' : '';
  }
}
