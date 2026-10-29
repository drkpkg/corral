import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  ElementRef,
  booleanAttribute,
  inject,
  input,
  signal,
  viewChild,
} from '@angular/core';

const SHOW_DELAY_MS = 150;
const HIDE_DELAY_MS = 120;
/** Half the tooltip's max width plus a margin, so it never runs off the viewport. */
const HALF_WIDTH_PX = 128;
/** Below this much room above the trigger the tooltip opens underneath it. */
const ROOM_ABOVE_PX = 56;

/**
 * A secondary fact moved out of the layout and into a tooltip.
 *
 *   <corral-tip text="Reservado, no ocupado" />            an info icon
 *   <corral-tip text="…">any trigger</corral-tip>
 *   <corral-tip text="declarados 64 GB" dotted>32 GB</corral-tip>
 *
 * What it must keep doing for the text to be worth hiding (WCAG 1.4.13):
 * - it opens on keyboard focus and on a tap, not only on hover, since a phone has none;
 * - Escape closes it without moving the pointer, and the pointer can move onto it;
 * - the text is in the DOM as `sr-only` whether or not it is open, so a screen reader
 *   reads it with the trigger instead of depending on `aria-describedby` into an element
 *   that only exists while it is shown.
 *
 * It is `position: fixed` (styles.css, `.corral-tooltip`) because tables sit inside
 * `overflow-x-auto`, which would clip anything absolutely positioned. Fixed coordinates
 * go stale when the page scrolls, so scrolling closes it.
 *
 * Do not put one inside a link or a button: the trigger is focusable on its own.
 */
@Component({
  selector: 'corral-tip',
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: {
    class: 'inline-flex align-middle',
    '(window:scroll)': 'close()',
    '(window:resize)': 'close()',
    '(document:keydown.escape)': 'close()',
  },
  template: `
    <span
      #trigger
      tabindex="0"
      class="inline-flex cursor-help items-center"
      [class.underline]="dotted()"
      [class.decoration-dotted]="dotted()"
      [class.underline-offset-2]="dotted()"
      (mouseenter)="hoverIn()"
      (mouseleave)="hoverOut()"
      (focus)="openNow()"
      (blur)="close()"
      (click)="openNow()"
    >
      <ng-content><svg class="m-1 size-3.5 text-muted" viewBox="0 0 16 16" aria-hidden="true"><circle cx="8" cy="8" r="7" fill="none" stroke="currentColor" stroke-width="1.5"/><path d="M8 7v4.5M8 4.6v.1" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/></svg></ng-content>
      <span class="sr-only"> ({{ text() }})</span>
    </span>
    @if (open()) {
      <span
        class="corral-tooltip"
        aria-hidden="true"
        [class.corral-tooltip-below]="below()"
        [style.left.px]="x()"
        [style.top.px]="y()"
        (mouseenter)="hoverIn()"
        (mouseleave)="hoverOut()"
      >{{ text() }}</span>
    }
  `,
})
export class TipComponent {
  readonly text = input.required<string>();
  /** Underline the trigger, for a tip on a value rather than on an icon. */
  readonly dotted = input(false, { transform: booleanAttribute });

  protected readonly open = signal(false);
  protected readonly below = signal(false);
  protected readonly x = signal(0);
  protected readonly y = signal(0);

  private readonly trigger = viewChild.required<ElementRef<HTMLElement>>('trigger');
  private timer: ReturnType<typeof setTimeout> | null = null;

  constructor() {
    inject(DestroyRef).onDestroy(() => this.clearTimer());
  }

  protected hoverIn(): void {
    this.clearTimer();
    if (!this.open()) {
      this.timer = setTimeout(() => this.openNow(), SHOW_DELAY_MS);
    }
  }

  protected hoverOut(): void {
    this.clearTimer();
    this.timer = setTimeout(() => this.close(), HIDE_DELAY_MS);
  }

  openNow(): void {
    this.clearTimer();
    const rect = this.trigger().nativeElement.getBoundingClientRect();
    const half = Math.min(HALF_WIDTH_PX, window.innerWidth / 2);
    const centre = rect.left + rect.width / 2;
    this.x.set(Math.min(Math.max(centre, half), window.innerWidth - half));
    const below = rect.top < ROOM_ABOVE_PX;
    this.below.set(below);
    this.y.set(below ? rect.bottom : rect.top);
    this.open.set(true);
  }

  close(): void {
    this.clearTimer();
    this.open.set(false);
  }

  private clearTimer(): void {
    if (this.timer !== null) {
      clearTimeout(this.timer);
      this.timer = null;
    }
  }
}
