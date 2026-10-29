import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  effect,
  input,
  output,
  viewChild,
} from '@angular/core';

/**
 * A modal dialog on the native `<dialog>` (focus trapped, Escape closes, the page behind
 * inert). Open while `open()` is true; `closed` fires on Escape, the backdrop or a close.
 */
@Component({
  selector: 'corral-dialog',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <dialog #dialog [attr.aria-labelledby]="titleId()" (close)="closed.emit()" (click)="backdrop($event)"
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
  readonly closed = output<void>();
  private static next = 0;
  protected readonly titleId = input(`corral-dialog-${DialogComponent.next++}`);
  private readonly dialog = viewChild.required<ElementRef<HTMLDialogElement>>('dialog');

  constructor() {
    effect(() => {
      const element = this.dialog().nativeElement;
      if (this.open() && !element.open) {
        element.showModal();
      } else if (!this.open() && element.open) {
        element.close();
      }
    });
  }

  protected backdrop(event: MouseEvent): void {
    if (event.target === this.dialog().nativeElement) {
      this.dialog().nativeElement.close();
    }
  }
}
