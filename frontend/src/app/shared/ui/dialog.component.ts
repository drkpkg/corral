import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  effect,
  input,
  output,
  signal,
  viewChild,
} from '@angular/core';

/**
 * A modal dialog on the native `<dialog>` (focus trapped, Escape closes, the page behind
 * inert). Open while `open()` is true; `closed` fires on Escape, the backdrop or a close.
 *
 * While `busy()`, the action it started is still running: Escape and the backdrop do nothing and
 * `closed` does not fire, so the result shows where it was asked for (docs/design.md, "Dialog").
 * The owner shows a refusal inside the dialog, as an alert above its buttons.
 */
@Component({
  selector: 'corral-dialog',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <dialog #dialog [attr.aria-labelledby]="titleId()" [attr.aria-busy]="busy() ? 'true' : null" [attr.closedby]="busy() ? 'none' : null"
            (cancel)="cancel($event)" (close)="nativeClose()" (click)="backdrop($event)"
            class="m-auto w-[min(32rem,calc(100vw-2rem))] rounded-panel border border-line bg-surface p-0 text-ink shadow-dialog backdrop:bg-inverse/40">
      <div class="flex flex-col gap-4 p-6">
        <h2 class="text-section" [id]="titleId()">{{ heading() }}</h2>
        <ng-content />
      </div>
    </dialog>
  `,
})
export class DialogComponent {
  readonly heading = input.required<string>();
  readonly open = input(false);
  readonly busy = input(false);
  readonly closed = output<void>();
  private static next = 0;
  protected readonly titleId = input(`corral-dialog-${DialogComponent.next++}`);
  private readonly dialog = viewChild.required<ElementRef<HTMLDialogElement>>('dialog');
  private readonly nativeCloses = signal(0);

  constructor() {
    effect(() => {
      // Also after the browser closed it: if the owner still says open (it is busy, or it
      // refused), it is shown again. Otherwise the two would disagree and it could not reopen.
      this.nativeCloses();
      const element = this.dialog().nativeElement;
      if (this.open() && !element.open) {
        element.showModal();
      } else if (!this.open() && element.open) {
        element.close();
      }
    });
  }

  protected cancel(event: Event): void {
    if (this.busy()) {
      event.preventDefault();
    }
  }

  /** A second Escape in a row closes without `cancel`, so busy is checked here too. */
  protected nativeClose(): void {
    if (!this.busy()) {
      this.closed.emit();
    }
    this.nativeCloses.update((n) => n + 1);
  }

  protected backdrop(event: MouseEvent): void {
    if (event.target === this.dialog().nativeElement && !this.busy()) {
      this.dialog().nativeElement.close();
    }
  }
}
