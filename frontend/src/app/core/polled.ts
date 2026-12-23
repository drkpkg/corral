import { signal } from '@angular/core';

import { apiErrorMessage } from './api-error';

export const POLL_MS = 1500;

/**
 * One API read, asked again every 1.5 s while what it shows is still changing, and until a first
 * answer arrives.
 */
export class Polled<T> {
  readonly view = signal<T | null>(null);
  readonly error = signal('');

  private timer: ReturnType<typeof setTimeout> | undefined;
  private round = 0;
  private wasChanging = false;

  constructor(
    private readonly read: () => Promise<T>,
    private readonly changing: (view: T) => boolean,
    /** The words for a failure that came without any. */
    private readonly failed: () => string,
    /** What was changing has finished. */
    private readonly settled: () => void = () => {},
  ) {}

  async reload(): Promise<void> {
    const round = ++this.round;
    clearTimeout(this.timer);
    try {
      const view = await this.read();
      if (round !== this.round) {
        return;
      }
      this.view.set(view);
      this.error.set('');
    } catch (error) {
      if (round !== this.round) {
        return;
      }
      this.error.set(apiErrorMessage(error, this.failed()));
    }
    const view = this.view();
    const changing = !!view && this.changing(view);
    if (changing || !view) {
      this.timer = setTimeout(() => void this.reload(), POLL_MS);
    }
    if (this.wasChanging && !changing) {
      this.settled();
    }
    this.wasChanging = changing;
  }

  stop(): void {
    this.round++;
    clearTimeout(this.timer);
  }
}
