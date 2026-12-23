import { signal } from '@angular/core';

const TICK_MS = 1000;
const tick = signal(0);

/**
 * The time now. Read in a template or a `computed`, it is read again on every tick while the
 * clock runs, so an age ("hace 2 min") keeps counting when no new data arrives (docs/design.md,
 * "Formats"). With the clock stopped it is the plain time.
 */
export function now(): number {
  tick();
  return Date.now();
}

/** Starts the tick and returns what stops it. The signed-in shell holds it. */
export function startClock(): () => void {
  const timer = setInterval(() => tick.update((n) => n + 1), TICK_MS);
  return () => clearInterval(timer);
}
