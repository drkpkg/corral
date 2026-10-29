import { Injectable, computed } from '@angular/core';

import { LiveEvent } from './api-types';
import { LiveStream } from './live-stream';

/**
 * Incus's lifecycle events, live: who did what to which object, from corral or from anywhere
 * else. Missed events are not sent again, so a `status` item means "read afresh".
 */
@Injectable({ providedIn: 'root' })
export class EventsService extends LiveStream<LiveEvent> {
  protected readonly path = '/api/v1/events/stream';
  protected readonly keep = 200;

  readonly status = computed(() => {
    const statuses = this.items().filter((i) => i.kind === 'status');
    return statuses.at(-1) ?? null;
  });

  protected history(message: Record<string, unknown>): LiveEvent[] | null {
    return message['type'] === 'history' ? (message['items'] as LiveEvent[]) : null;
  }

  protected item(message: Record<string, unknown>): LiveEvent | null {
    return message['type'] === 'item' ? (message['item'] as LiveEvent) : null;
  }
}
