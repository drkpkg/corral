import { StackSchedule } from '../../core/api-types';

/** corral's clock looks every 20 s, so what was due may start that much later. */
const STARTS_WITHIN_MS = 30_000;
const SOON_MS = 5_000;
const LATE_MS = 60_000;
/** Also keeps the wait under what a browser timer can hold. */
const LONGEST_MS = 3_600_000;

type Times = {
  readonly next_at: StackSchedule['next_at'];
  readonly check: Pick<StackSchedule['check'], 'next_at'>;
  readonly prune: Pick<StackSchedule['prune'], 'next_at'>;
};

/**
 * When a schedule on screen has to be read again. Its next times go out of date when the first of
 * them passes. Nothing in the answer says that a check or a cleanup was just due and has not
 * started, so the times of the answer before are remembered, and it is read a few more times.
 */
export class DueReads {
  private shown: number[] = [];
  private passed = -Infinity;

  /** Milliseconds until the next read, or null when nothing is due. */
  wait(schedule: Times | null | undefined, now: number): number | null {
    const times = [schedule?.next_at, schedule?.check.next_at, schedule?.prune.next_at]
      .filter((at): at is string => !!at)
      .map((at) => Date.parse(at));
    this.passed = Math.max(this.passed, ...[...this.shown, ...times].filter((at) => at <= now));
    this.shown = times;
    if (now - this.passed < STARTS_WITHIN_MS) {
      return SOON_MS;
    }
    if (!times.length) {
      return null;
    }
    const next = Math.min(...times) - now;
    return next <= 0 ? LATE_MS : Math.min(Math.max(next, SOON_MS), LONGEST_MS);
  }
}
