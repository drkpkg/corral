import { DestroyRef, Directive, ElementRef, afterNextRender, inject, input } from '@angular/core';

/**
 * Table styling as directives on the real elements, so semantics and screen
 * reader behaviour stay intact — a div-based "table" component would have to
 * rebuild all of it with ARIA.
 *
 *   <table corralTable>
 *     <thead><tr><th>Nombre</th>…
 *
 * At phone width the table is drawn as a list (styles.css, `table[data-stack]`): one
 * block per row, its first cell as the title and every other cell as "LABEL value".
 * The label is the column's header, copied onto each cell here rather than written into
 * every template, so a column added tomorrow is labelled without anybody remembering to.
 * `[stack]="false"` keeps a table a table — the roles matrix is a grid that fits.
 */
@Directive({
  selector: 'table[corralTable]',
  host: {
    class: 'w-full border-collapse',
    '[class.text-body]': '!dense()',
    '[class.text-small]': 'dense()',
    '[attr.data-stack]': 'stack() ? "" : null',
  },
})
export class TableDirective {
  readonly stack = input(true);
  /** Log-like tables (operations, audit, backups) are set a step smaller. */
  readonly dense = input(false);

  constructor() {
    const table = inject<ElementRef<HTMLTableElement>>(ElementRef).nativeElement;
    const destroyRef = inject(DestroyRef);
    // Browser only: the server renders the table, the labels arrive with hydration, and
    // until then a phone shows the cells without their names rather than nothing.
    afterNextRender(() => {
      labelCells(table);
      // Rows come and go with every @for; attributes are not observed, so writing them
      // cannot re-trigger the observer.
      const observer = new MutationObserver(() => labelCells(table));
      observer.observe(table, { childList: true, subtree: true });
      destroyRef.onDestroy(() => observer.disconnect());
    });
  }
}

/**
 * Give every part of `table` its explicit ARIA role and every body cell its column's
 * header text as `data-label`.
 *
 * The roles are the price of the list layout: `display: block` on table parts makes
 * WebKit drop their implicit semantics, so a screen reader on an iPhone would read the
 * list as loose text. Stated explicitly they survive whatever the stylesheet does.
 * Only this table's own parts are touched, never a table nested inside a cell.
 */
export function labelCells(table: HTMLTableElement): void {
  table.setAttribute('role', 'table');
  const headers: string[] = [];
  const headRow = table.tHead?.rows[0];
  if (headRow) {
    for (const th of Array.from(headRow.cells)) {
      const span = th.colSpan || 1;
      for (let i = 0; i < span; i++) {
        headers.push((th.textContent ?? '').replace(/\s+/g, ' ').trim());
      }
    }
  }
  for (const section of [table.tHead, ...Array.from(table.tBodies), table.tFoot]) {
    if (!section) continue;
    setIfChanged(section, 'role', 'rowgroup');
    for (const row of Array.from(section.rows)) {
      setIfChanged(row, 'role', 'row');
      let column = 0;
      for (const cell of Array.from(row.cells)) {
        if (cell.tagName === 'TH') {
          setIfChanged(cell, 'role', cell.scope === 'row' ? 'rowheader' : 'columnheader');
        } else {
          setIfChanged(cell, 'role', 'cell');
          if (section !== table.tHead && (cell.colSpan || 1) === 1) {
            setIfChanged(cell, 'data-label', headers[column] ?? '');
          }
        }
        column += cell.colSpan || 1;
      }
    }
  }
}

function setIfChanged(element: Element, name: string, value: string): void {
  if (element.getAttribute(name) !== value) {
    element.setAttribute(name, value);
  }
}

@Directive({
  selector: 'th[corralTh]',
  host: {
    class:
      'bg-sunken px-3 py-2.5 text-left text-meta font-semibold whitespace-nowrap text-ink-soft',
  },
})
export class TableHeaderCellDirective {}

@Directive({
  selector: 'td[corralTd]',
  host: { class: 'border-t border-line-soft px-3 py-2.5 align-middle text-small text-ink whitespace-nowrap' },
})
export class TableCellDirective {}

/**
 * A body row. Only a row marked `data-opens` (one that opens something) is lit on hover: a
 * static row that lights up reads as a link that does not work.
 */
@Directive({
  selector: 'tr[corralTr]',
  host: {
    class: 'transition-colors data-[opens]:hover:bg-accent-soft/60 aria-selected:bg-accent-soft ' +
      'aria-selected:shadow-[inset_3px_0_0_var(--color-accent)]',
  },
})
export class TableRowDirective {}
