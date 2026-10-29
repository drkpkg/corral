import { Injectable, computed } from '@angular/core';

import { MonitorSample } from './api-types';
import { LiveStream } from './live-stream';

/**
 * The live monitor's one websocket (PLAN 5.2), shared by every page that shows it: the server
 * samples Incus once and streams to all of them. Pages `acquire()` it while they are open; the
 * socket closes when the last one releases it, and reconnects by itself while one is open. It
 * also closes while the tab is hidden: each reading crosses the cluster's network.
 */
@Injectable({ providedIn: 'root' })
export class MonitorService extends LiveStream<MonitorSample> {
  protected readonly path = '/api/v1/monitor/stream';
  protected readonly keep = 300;
  protected override readonly pausesWhenHidden = true;

  readonly samples = this.items;
  readonly latest = computed(() => this.samples().at(-1) ?? null);

  /** One instance's values over the kept samples, oldest first (null where unknown). */
  instanceSeries(key: string, pick: (i: NonNullable<MonitorSample['instances'][string]>) => number | null) {
    return this.samples().map((s) => {
      const instance = s.instances[key];
      return instance ? pick(instance) : null;
    });
  }

  protected history(message: Record<string, unknown>): MonitorSample[] | null {
    return message['type'] === 'history' ? (message['samples'] as MonitorSample[]) : null;
  }

  protected item(message: Record<string, unknown>): MonitorSample | null {
    return message['type'] === 'sample' ? (message['sample'] as MonitorSample) : null;
  }
}
