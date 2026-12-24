import { Injectable, computed } from '@angular/core';

import { MonitorSample } from './api-types';
import { now } from './clock';
import { LiveStream } from './live-stream';

/** The sampler reads every 2 s. A sample this old means the stream stopped, or the tab was away. */
export const STALE_MS = 15000;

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
  /**
   * When the latest sample was taken. A live sample counts from its arrival, so a browser clock
   * that differs from the server's changes nothing. The history's last sample has only the
   * server's stamp.
   */
  readonly sampleAt = computed(() => (this.latest() ? (this.receivedAt() ?? this.latest()!.at) : null));
  /** True when the latest sample is too old to show as live (docs/design.md, "Connection"). */
  readonly stale = computed(() => {
    const at = this.sampleAt();
    return at !== null && now() - at > STALE_MS;
  });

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
