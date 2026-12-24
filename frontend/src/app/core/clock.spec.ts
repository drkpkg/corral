import { computed } from '@angular/core';

import { formatWhen } from '../shared/format';
import { startClock } from './clock';

describe('the clock', () => {
  beforeEach(() => vi.useFakeTimers({ now: new Date('2026-12-01T12:00:00Z') }));
  afterEach(() => vi.useRealTimers());

  it('makes an age read in a computed count on, and stops when released', () => {
    const age = computed(() => formatWhen('2026-12-01T11:59:40Z'));
    const stop = startClock();
    expect(age()).toMatch(/20 s/);
    vi.advanceTimersByTime(25000);
    expect(age()).toMatch(/45 s/);
    stop();
    vi.advanceTimersByTime(60000);
    expect(age()).toMatch(/45 s/);
  });
});
