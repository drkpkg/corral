import { TestBed } from '@angular/core/testing';

import { MetricCardComponent } from './metric-card.component';
import { ToastService } from './toast';

function render(inputs: Record<string, unknown>): HTMLElement {
  const fixture = TestBed.createComponent(MetricCardComponent);
  for (const [name, value] of Object.entries({ label: 'Memoria', ...inputs })) {
    fixture.componentRef.setInput(name, value);
  }
  fixture.detectChanges();
  return fixture.nativeElement as HTMLElement;
}

describe('MetricCardComponent', () => {
  it('shows "no data" as a dash and stripes, never as zero', () => {
    const card = render({ state: 'nodata', value: '0' });
    expect(card.textContent).toContain('—');
    expect(card.textContent).not.toContain('0');
    expect(card.querySelector('.corral-no-data')).not.toBeNull();
  });

  it('colours the bar by the 75 and 90 % thresholds', () => {
    const bar = (share: number) => render({ share, value: '1' }).querySelector('[role=img] > div')!.className;
    expect(bar(0.5)).toContain('bg-accent');
    expect(bar(0.8)).toContain('bg-warning');
    expect(bar(0.95)).toContain('bg-danger');
  });

  it('greys a stale reading and keeps its note', () => {
    const card = render({ state: 'stale', share: 0.4, value: '42', note: 'Última lectura hace 14 min' });
    expect(card.className).toContain('bg-canvas');
    expect(card.textContent).toContain('Última lectura hace 14 min');
  });

  it('is a skeleton while loading', () => {
    expect(render({ state: 'loading' }).querySelector('[aria-busy=true]')).not.toBeNull();
  });
});

describe('ToastService', () => {
  it('keeps at most three and dismisses on request', () => {
    const toasts = TestBed.inject(ToastService);
    ['a', 'b', 'c', 'd'].forEach((m) => toasts.show(m));
    expect(toasts.toasts().map((t) => t.message)).toEqual(['b', 'c', 'd']);
    toasts.dismiss(toasts.toasts()[0].id);
    expect(toasts.toasts().map((t) => t.message)).toEqual(['c', 'd']);
  });
});
