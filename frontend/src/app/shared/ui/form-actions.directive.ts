import { Directive } from '@angular/core';

/**
 * A form's Save/Cancel row.
 *
 * On a phone a long form puts its submit button several screens down, so the row is pinned
 * just above the tab bar while the form is on screen (sticky, so it settles back into the
 * card at the end) and its buttons share the width, the primary one under the thumb. It
 * floats as its own small panel rather than bleeding to the edges, because the forms it
 * sits in have different paddings and a bar that almost reaches the edge reads as a bug.
 * From `sm` up it is whatever row the form drew.
 */
@Directive({
  selector: '[corralFormActions]',
  host: {
    class:
      'max-sm:sticky max-sm:bottom-[calc(4rem+env(safe-area-inset-bottom))] max-sm:z-10 ' +
      'max-sm:rounded-card max-sm:border max-sm:border-line max-sm:bg-surface max-sm:p-2 ' +
      'max-sm:shadow-raised max-sm:*:flex-1',
  },
})
export class FormActionsDirective {}
