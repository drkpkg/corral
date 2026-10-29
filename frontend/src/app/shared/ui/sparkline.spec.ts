import { TestBed } from '@angular/core/testing';

import { SparklineComponent } from './sparkline.component';

function render(values: (number | null)[], max: number | null = null): SVGPathElement[] {
  const fixture = TestBed.createComponent(SparklineComponent);
  fixture.componentRef.setInput('values', values);
  fixture.componentRef.setInput('max', max);
  fixture.detectChanges();
  return Array.from(fixture.nativeElement.querySelectorAll('path:not([stroke-dasharray])'));
}

describe('SparklineComponent', () => {
  it('draws one line per run of known values: an unknown point is a gap, not a zero', () => {
    const lines = render([1, 2, null, 3, 4]);
    expect(lines.length).toBe(2);
  });

  it('draws nothing when nothing is known', () => {
    expect(render([null, null]).length).toBe(0);
    expect(render([]).length).toBe(0);
  });

  it('scales to a stated maximum', () => {
    const [line] = render([2, 2], 4);
    expect(line.getAttribute('d')).toContain(',15.00');   // half of the 28-unit height, plus 1
  });
});

describe('SparklineComponent, two series', () => {
  it('draws the second series dashed in the same colour', () => {
    const fixture = TestBed.createComponent(SparklineComponent);
    fixture.componentRef.setInput('values', [1, 2, 3]);
    fixture.componentRef.setInput('second', [1, 1, 1]);
    fixture.componentRef.setInput('series', 'net');
    fixture.detectChanges();
    const dashed = fixture.nativeElement.querySelector('path[stroke-dasharray]');
    expect(dashed.getAttribute('class')).toContain('stroke-chart-net');
    const solid = fixture.nativeElement.querySelector('path:not([stroke-dasharray])');
    expect(solid.getAttribute('class')).toContain('stroke-chart-net');
  });
});
