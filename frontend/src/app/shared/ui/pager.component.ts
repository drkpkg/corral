import { ChangeDetectionStrategy, Component, Signal, computed, input, signal } from '@angular/core';

import { t } from '../../core/i18n';
import { IconComponent } from './icon.component';
import { TooltipDirective } from './tooltip.directive';

export const PAGE_SIZE = 10;

/**
 * One page of `rows` at a time. The page is clamped, not reset, when the rows change under it
 * (every 15 s refresh), so a reader on page 3 stays there while page 3 exists.
 *
 *   protected readonly pages = new Pages(this.rows);
 *   @for (row of pages.items(); …)   <corral-pager [pages]="pages" />
 */
export class Pages<T> {
  private readonly wanted = signal(0);
  readonly total = computed(() => this.rows().length);
  readonly count = computed(() => Math.max(1, Math.ceil(this.total() / this.size)));
  readonly page = computed(() => Math.min(this.wanted(), this.count() - 1));
  readonly items = computed(() => this.rows().slice(this.page() * this.size, (this.page() + 1) * this.size));
  readonly first = computed(() => (this.total() ? this.page() * this.size + 1 : 0));
  readonly last = computed(() => Math.min(this.total(), (this.page() + 1) * this.size));

  constructor(
    private readonly rows: Signal<readonly T[]>,
    readonly size = PAGE_SIZE,
  ) {}

  go(page: number): void {
    this.wanted.set(Math.max(0, Math.min(page, this.count() - 1)));
  }
}

/** Where a paged list stands and the way to the next page. Absent while one page holds it all. */
@Component({
  selector: 'corral-pager',
  imports: [IconComponent, TooltipDirective],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'contents' },
  template: `
    @if (pages().count() > 1) {
      <nav class="flex items-center justify-end gap-2 px-4 py-2 text-small text-muted" [attr.aria-label]="label() || t().ui.pager.pages">
        <span aria-live="polite">{{ t().ui.pager.range(pages().first(), pages().last(), pages().total()) }}</span>
        <button type="button" class="inline-flex size-8 items-center justify-center rounded-control border border-line bg-surface text-ink hover:bg-sunken disabled:cursor-not-allowed disabled:text-faint pointer-coarse:size-11"
                [corralTooltip]="t().ui.pager.previous" [disabled]="pages().page() === 0" (click)="pages().go(pages().page() - 1)">
          <corral-icon name="chevron-left" />
        </button>
        <span class="tabular-nums">{{ pages().page() + 1 }} / {{ pages().count() }}</span>
        <button type="button" class="inline-flex size-8 items-center justify-center rounded-control border border-line bg-surface text-ink hover:bg-sunken disabled:cursor-not-allowed disabled:text-faint pointer-coarse:size-11"
                [corralTooltip]="t().ui.pager.next" [disabled]="pages().page() >= pages().count() - 1" (click)="pages().go(pages().page() + 1)">
          <corral-icon name="chevron-right" />
        </button>
      </nav>
    }
  `,
})
export class PagerComponent {
  readonly pages = input.required<Pages<unknown>>();
  readonly label = input('');
  protected readonly t = t;
}
