import { Directive, computed, input, signal } from '@angular/core';

const BASE =
  'block w-full rounded-control border bg-surface px-3 text-body text-ink ' +
  'placeholder:text-faint disabled:bg-sunken disabled:text-muted';

/**
 * Input/select/textarea styling, applied to the native element so Angular forms,
 * validation and native keyboard behaviour are untouched.
 *
 * `invalid` is an explicit input rather than a `:invalid` selector: Angular's
 * form state (touched/dirty) is what decides when a field should look wrong, and
 * the CSS pseudo-class fires immediately on an empty required field, painting a
 * pristine form red before anyone has typed.
 */
@Directive({
  selector: 'input[corralControl], select[corralControl], textarea[corralControl]',
  host: {
    '[class]': 'classes()',
    '[attr.aria-invalid]': 'invalid() ? "true" : null',
    '[attr.aria-describedby]': 'describedBy()',
  },
})
export class ControlDirective {
  readonly invalid = input(false);

  /**
   * Set by the enclosing `<corral-field>`, not by the caller.
   *
   * The field owns the hint and error elements and knows their ids; leaving the
   * caller to write `[attr.aria-describedby]="field.describedBy()"` by hand is how
   * the association silently goes missing — which is exactly what happened: the
   * field computed the value and nothing ever bound it, so a screen reader never
   * announced the error.
   */
  readonly describedBy = signal<string | null>(null);

  protected readonly classes = computed(() => {
    const border = this.invalid() ? 'border-danger' : 'border-line';
    // 36 px high, 44 under a finger; the 16px text that goes with it is global (styles.css),
    // because it must also reach the fields that do not use this directive.
    return `${BASE} ${border} min-h-9 py-1.5 pointer-coarse:min-h-11`;
  });
}
