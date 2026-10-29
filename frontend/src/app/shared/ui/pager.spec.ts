import { signal } from '@angular/core';

import { Pages } from './pager.component';

const range = (n: number) => Array.from({ length: n }, (_, i) => i);

describe('Pages', () => {
  it('shows ten rows a page, and where the page stands', () => {
    const pages = new Pages(signal(range(25)));
    expect(pages.items()).toEqual(range(10));
    expect(pages.count()).toBe(3);
    pages.go(2);
    expect(pages.items()).toEqual([20, 21, 22, 23, 24]);
    expect([pages.first(), pages.last(), pages.total()]).toEqual([21, 25, 25]);
  });

  it('keeps the page within bounds when asked for one that does not exist', () => {
    const pages = new Pages(signal(range(25)));
    pages.go(9);
    expect(pages.page()).toBe(2);
    pages.go(-3);
    expect(pages.page()).toBe(0);
  });

  it('clamps, not resets, when the rows shrink under it', () => {
    const rows = signal(range(35));
    const pages = new Pages(rows);
    pages.go(3);
    rows.set(range(15));
    expect(pages.page()).toBe(1);
    expect(pages.items()).toEqual(range(15).slice(10));
    rows.set(range(35));
    expect(pages.page()).toBe(3);
  });

  it('is one empty page when there is nothing', () => {
    const pages = new Pages(signal<number[]>([]));
    expect([pages.count(), pages.page(), pages.first(), pages.last()]).toEqual([1, 0, 0, 0]);
    expect(pages.items()).toEqual([]);
  });
});
