import { TestBed } from '@angular/core/testing';

import { setLang } from '../../core/i18n';
import { NetChartComponent, mirroredRuns } from './net-chart.component';

describe('mirroredRuns', () => {
  it('draws received above the baseline and sent below it, on one scale', () => {
    const [up] = mirroredRuns([0, 10], 10, 1);
    const [down] = mirroredRuns([0, 5], 10, -1);
    expect(up.line).toBe('M0.00,20.00 L100.00,1.00');
    expect(down.line).toBe('M0.00,20.00 L100.00,29.50');
    expect(up.area.startsWith('M0.00,20')).toBe(true);
    expect(up.area.endsWith('L100.00,20 Z')).toBe(true);
  });

  it('leaves a gap where a value is unknown, never a zero', () => {
    expect(mirroredRuns([1, 2, null, 3, 4], 4, 1).length).toBe(2);
    expect(mirroredRuns([null, null], 4, 1)).toEqual([]);
  });

  it('still shows a lone known sample', () => {
    const [run] = mirroredRuns([null, 4, null], 4, 1);
    expect(run.line).toBe('M25.00,1.00 L75.00,1.00');
  });
});

describe('NetChartComponent', () => {
  beforeEach(() => setLang('es'));

  function render(rx: (number | null)[], tx: (number | null)[]): HTMLElement {
    const fixture = TestBed.createComponent(NetChartComponent);
    fixture.componentRef.setInput('rx', rx);
    fixture.componentRef.setInput('tx', tx);
    fixture.componentRef.setInput('label', 'Red');
    fixture.detectChanges();
    return fixture.nativeElement;
  }

  function text(element: Element): string {
    return (element.textContent ?? '').replace(/\s+/g, ' ');
  }

  it('names each direction in words, with its latest value and the peak', () => {
    const shown = text(render([125_000, 250_000], [12_500, null]));
    expect(shown).toContain('↓ 2,0 Mbit/s recibido');
    expect(shown).toContain('↑ — enviado');
    expect(shown).toContain('pico ↓ 2,0 Mbit/s · ↑ 100 kbit/s');
  });

  it('says what it shows to a screen reader', () => {
    const svg = render([125_000], [125_000]).querySelector('svg')!;
    expect(svg.getAttribute('aria-label')!.replace(/\s+/g, ' ')).toContain('recibido 1,0 Mbit/s');
  });
});
