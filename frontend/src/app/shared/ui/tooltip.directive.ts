import { DestroyRef, Directive, ElementRef, inject, input } from '@angular/core';

const SHOW_DELAY_MS = 300;
const HALF_WIDTH_PX = 128;
const ROOM_ABOVE_PX = 56;

/**
 * The name of an icon-only control, shown as a tooltip and given as its accessible name.
 *
 *   <button corralButton size="sm" corralTooltip="Copiar"><corral-icon name="copy" /></button>
 *
 * It is `corral-tip` for the case `corral-tip` cannot take: the trigger is the button itself.
 * The tooltip is one element on `document.body` (styles.css, `.corral-tooltip`), placed through
 * the CSSOM, which the panel's CSP does not govern. It opens on hover and on keyboard focus, and
 * Escape, blur and scrolling close it.
 */
@Directive({
  selector: '[corralTooltip]',
  host: {
    '[attr.aria-label]': 'corralTooltip()',
    '(mouseenter)': 'later()',
    '(mouseleave)': 'hide()',
    '(focus)': 'show()',
    '(blur)': 'hide()',
    '(click)': 'hide()',
    '(document:keydown.escape)': 'hide()',
    '(window:scroll)': 'hide()',
  },
})
export class TooltipDirective {
  readonly corralTooltip = input.required<string>();
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef).nativeElement;
  private tip: HTMLElement | null = null;
  private timer: ReturnType<typeof setTimeout> | null = null;

  constructor() {
    inject(DestroyRef).onDestroy(() => this.hide());
  }

  protected later(): void {
    this.clear();
    this.timer = setTimeout(() => this.show(), SHOW_DELAY_MS);
  }

  protected show(): void {
    this.clear();
    if (!this.tip) {
      this.tip = document.createElement('span');
      this.tip.className = 'corral-tooltip';
      this.tip.setAttribute('aria-hidden', 'true');
      document.body.appendChild(this.tip);
    }
    this.tip.textContent = this.corralTooltip();
    const rect = this.host.getBoundingClientRect();
    const half = Math.min(HALF_WIDTH_PX, window.innerWidth / 2);
    const below = rect.top < ROOM_ABOVE_PX;
    this.tip.classList.toggle('corral-tooltip-below', below);
    this.tip.style.left = `${Math.min(Math.max(rect.left + rect.width / 2, half), window.innerWidth - half)}px`;
    this.tip.style.top = `${below ? rect.bottom : rect.top}px`;
  }

  protected hide(): void {
    this.clear();
    this.tip?.remove();
    this.tip = null;
  }

  private clear(): void {
    if (this.timer !== null) {
      clearTimeout(this.timer);
      this.timer = null;
    }
  }
}
