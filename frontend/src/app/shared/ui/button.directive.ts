import { Directive, computed, input } from '@angular/core';

export type ButtonVariant = 'primary' | 'secondary' | 'ghost' | 'danger';
export type ButtonSize = 'sm' | 'md' | 'icon';

// No focus utilities here on purpose: the console has exactly one focus treatment,
// defined once in styles.css. Repeating it per component is how it drifts — this
// directive used to set its own focus outline colour, and the ring measured white in
// the browser (the colour utility never won), i.e. an invisible focus indicator on a
// white card.
//
// The class name is deliberately not written out even in prose: Tailwind scans this
// file as plain text, so mentioning a utility here is enough to emit dead CSS for it.
const BASE =
  'relative inline-flex items-center justify-center gap-2 rounded-control font-medium ' +
  'whitespace-nowrap transition-colors duration-[120ms] disabled:cursor-not-allowed ' +
  'disabled:border-line disabled:bg-sunken disabled:text-faint';

// docs/design.md, "Button": a verb with its object ("Eliminar instancia"), 36 px high, 44 px
// under a finger. Destructive actions are a filled button, never a red link.
const VARIANTS: Record<ButtonVariant, string> = {
  primary: 'border border-accent bg-accent text-on-accent hover:border-accent-strong hover:bg-accent-strong',
  secondary: 'border border-line bg-surface text-ink hover:bg-sunken',
  ghost: 'border border-transparent bg-transparent text-ink-soft hover:bg-sunken hover:text-ink',
  danger: 'border border-danger bg-danger text-on-accent hover:brightness-90',
};

// On a touch screen a target is a finger, not a pointer: 44px is the size both
// platforms' guidelines draw the line at. `sm` stays a step smaller because it lives in
// table rows and toolbars, where three of them share a line.
const SIZES: Record<ButtonSize, string> = {
  sm: 'h-8 px-3 text-small pointer-coarse:h-11',
  md: 'h-9 px-4 text-body pointer-coarse:h-11',
  // An icon alone, named by `corralTooltip` (tooltip.directive.ts).
  icon: 'size-9 px-0 pointer-coarse:size-11',
};

/**
 * Applied to a native `<button>` or `<a>`, never wrapping one.
 *
 * A wrapper component would have to re-expose `type="submit"`, `disabled`,
 * `routerLink`, form participation and every aria-* the caller needs; as a
 * directive all of that keeps working because the element is still the real
 * element.
 *
 *   <button corralButton="primary" type="submit">Create instance</button>
 *   <a corralButton="ghost" [routerLink]="['..']">Back</a>
 */
@Directive({
  selector: 'button[corralButton], a[corralButton]',
  host: {
    '[class]': 'classes()',
    '[attr.aria-busy]': 'busy() ? "true" : null',
  },
})
export class ButtonDirective {
  readonly corralButton = input<ButtonVariant | ''>('');
  readonly size = input<ButtonSize>('md');
  /** While its action runs: the caller also swaps the label for the gerund ("Creando…"). */
  readonly busy = input(false);

  protected readonly classes = computed(() => {
    const variant = this.corralButton() || 'secondary';
    return `${BASE} ${VARIANTS[variant]} ${SIZES[this.size()]}${this.busy() ? ' cursor-progress' : ''}`;
  });
}
