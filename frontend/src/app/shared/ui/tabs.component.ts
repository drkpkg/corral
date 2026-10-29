import { ChangeDetectionStrategy, Component, ElementRef, inject, input, model } from '@angular/core';

export interface TabItem {
  readonly id: string;
  readonly label: string;
  readonly count?: number | null;
}

/**
 * A tab list (WAI-ARIA tabs): the selected tab is `model`, arrow keys move between tabs. The
 * panels are the caller's, shown with `@if (tab() === '…')`.
 */
@Component({
  selector: 'corral-tabs',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div role="tablist" [attr.aria-label]="label()" class="flex gap-1 overflow-x-auto overflow-y-hidden border-b border-line" (keydown)="keys($event)">
      @for (tab of tabs(); track tab.id) {
        <button type="button" role="tab" [id]="'tab-' + tab.id" [attr.aria-selected]="selected() === tab.id"
                [attr.tabindex]="selected() === tab.id ? 0 : -1" (click)="selected.set(tab.id)"
                class="-mb-px flex h-10 shrink-0 items-center gap-2 border-b-2 px-3 text-body font-medium transition-colors"
                [class.border-accent]="selected() === tab.id" [class.text-accent]="selected() === tab.id"
                [class.border-transparent]="selected() !== tab.id" [class.text-muted]="selected() !== tab.id">
          {{ tab.label }}
          @if (tab.count != null) {
            <span class="rounded-control bg-sunken px-1.5 text-meta text-ink-soft">{{ tab.count }}</span>
          }
        </button>
      }
    </div>
  `,
})
export class TabsComponent {
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);
  readonly tabs = input.required<TabItem[]>();
  readonly label = input<string>('Secciones');
  readonly selected = model.required<string>();

  protected keys(event: KeyboardEvent): void {
    const order = this.tabs().map((t) => t.id);
    const index = order.indexOf(this.selected());
    const step = { ArrowRight: 1, ArrowLeft: -1 }[event.key];
    if (step === undefined) {
      return;
    }
    event.preventDefault();
    const next = order[(index + step + order.length) % order.length];
    this.selected.set(next);
    this.host.nativeElement.querySelector<HTMLElement>(`#tab-${next}`)?.focus();
  }
}
