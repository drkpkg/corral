import {
  ChangeDetectionStrategy,
  Component,
  computed,
  contentChild,
  effect,
  input,
} from '@angular/core';

import { t } from '../../core/i18n';
import { ControlDirective } from './control.directive';
import { TipComponent } from './tip.component';

let nextId = 0;

/**
 * Label + control + hint/error, wired together.
 *
 * The point of a wrapper here is the wiring an accessible field needs and that
 * hand-written markup keeps forgetting: a real `for`/`id` pair, `aria-describedby`
 * pointing at whichever of hint/error is showing, and `aria-invalid` when it is
 * the error. The old forms had labels that were not associated with anything and
 * error text no screen reader announced.
 */
@Component({
  selector: 'corral-field',
  imports: [TipComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <!-- The tip sits beside the label, not inside it: a focusable trigger inside a
         <label> would move focus to the control on every tap meant to open it. -->
    <div class="flex items-center gap-1">
      <label class="text-small font-medium text-ink" [attr.for]="controlId()">
        {{ label() }}
        @if (required()) {
          <span class="text-danger" aria-hidden="true">*</span>
          <span class="sr-only">({{ t().ui.required }})</span>
        }
      </label>
      @if (tip()) {
        <corral-tip [text]="tip()" />
      }
    </div>

    <ng-content />

    @if (error()) {
      <p class="text-small text-danger" [id]="errorId()">{{ error() }}</p>
    } @else if (hint()) {
      <p class="text-small text-muted" [id]="hintId()">{{ hint() }}</p>
    }
  `,
  host: { class: 'flex flex-col gap-1.5' },
})
export class FieldComponent {
  readonly label = input.required<string>();
  /** Must match the id on the control projected inside. */
  readonly controlId = input.required<string>();
  readonly hint = input<string>('');
  /** A secondary fact behind an info icon next to the label; `hint` stays for what must be read. */
  readonly tip = input<string>('');
  readonly error = input<string>('');
  readonly required = input(false);
  protected readonly t = t;

  private readonly uid = `corral-field-${nextId++}`;
  readonly hintId = computed(() => `${this.uid}-hint`);
  readonly errorId = computed(() => `${this.uid}-error`);

  readonly describedBy = computed(() =>
    this.error() ? this.errorId() : this.hint() ? this.hintId() : null
  );

  /**
   * The projected control, wired up automatically.
   *
   * A content query reaches into projected content, which plain DI cannot: the
   * control lives in the *caller's* template, so it has no injector relationship
   * with this component. Pushing the id in from here means a caller only has to
   * put the control inside the field and the association is correct — including
   * when it flips from hint to error.
   */
  private readonly control = contentChild(ControlDirective);

  constructor() {
    effect(() => {
      this.control()?.describedBy.set(this.describedBy());
    });
  }
}
