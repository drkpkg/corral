import { DueReads } from './due-reads';

const NOW = Date.parse('2026-12-24T07:00:00Z');
const at = (seconds: number) => new Date(NOW + seconds * 1000).toISOString();
const times = (next: number | null, check: number | null = null) => ({
  next_at: next === null ? null : at(next), check: { next_at: check === null ? null : at(check) }, prune: { next_at: null },
});

describe('when a schedule has to be read again', () => {
  it('is at the first of its times, and within an hour for a far one', () => {
    expect(new DueReads().wait(times(900, 600), NOW)).toBe(600_000);
    expect(new DueReads().wait(times(90 * 86400), NOW)).toBe(3_600_000);
    expect(new DueReads().wait(null, NOW)).toBeNull();
  });

  it('is soon for as long as what was due can take to start, then at the next time', () => {
    const due = new DueReads();
    due.wait(times(10), NOW);
    expect(due.wait(times(86400), NOW + 10_000)).toBe(5_000);
    expect(due.wait(times(86400), NOW + 39_000)).toBe(5_000);
    expect(due.wait(times(86400), NOW + 41_000)).toBe(3_600_000);
  });

  it('does not hurry over a time that stays in the past', () => {
    expect(new DueReads().wait(times(-120), NOW)).toBe(60_000);
  });
});
