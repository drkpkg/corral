import { inject, signal } from '@angular/core';

import { AuthService } from './auth.service';

const RETRY_MS = 3000;

/**
 * One websocket shared by every page that shows a live feed from the server (ADR 0016): it
 * opens with the first page that `acquire()`s it, closes when the last one releases it, and
 * reconnects by itself while one is open. The server sends its history first, then each item.
 * A stream that `pausesWhenHidden` also closes while the tab is hidden and reopens when it is
 * shown, so a forgotten tab does not keep the server reading Incus.
 */
export abstract class LiveStream<T> {
  private readonly auth = inject(AuthService);

  readonly items = signal<T[]>([]);
  readonly connected = signal(false);
  /** When the last live item arrived, on this browser's clock; null when only the history has. */
  readonly receivedAt = signal<number | null>(null);

  private socket: WebSocket | null = null;
  private users = 0;
  private retry: ReturnType<typeof setTimeout> | null = null;

  protected abstract readonly path: string;
  protected abstract readonly keep: number;
  protected readonly pausesWhenHidden: boolean = false;
  /** The history message's items, or the one new item; null for anything else. */
  protected abstract history(message: Record<string, unknown>): T[] | null;
  protected abstract item(message: Record<string, unknown>): T | null;

  constructor() {
    document.addEventListener('visibilitychange', () => {
      if (!this.pausesWhenHidden || this.users === 0) {
        return;
      }
      if (document.hidden) {
        this.close();
      } else if (!this.socket) {
        this.open();
      }
    });
  }

  acquire(): () => void {
    this.users += 1;
    if (this.users === 1 && !this.paused()) {
      this.open();
    }
    let released = false;
    return () => {
      if (released) {
        return;
      }
      released = true;
      this.users -= 1;
      if (this.users === 0) {
        this.close();
      }
    };
  }

  private open(): void {
    const scheme = location.protocol === 'https:' ? 'wss' : 'ws';
    const socket = new WebSocket(`${scheme}://${location.host}${this.path}`);
    this.socket = socket;
    socket.onopen = () => this.connected.set(true);
    socket.onmessage = (event) => {
      const message = JSON.parse(event.data as string) as Record<string, unknown>;
      const history = this.history(message);
      if (history) {
        this.items.set(history.slice(-this.keep));
        this.receivedAt.set(null);
        return;
      }
      const item = this.item(message);
      if (item) {
        this.items.update((list) => [...list, item].slice(-this.keep));
        this.receivedAt.set(Date.now());
      }
    };
    socket.onclose = (event) => {
      this.connected.set(false);
      if (this.socket !== socket) {
        return;
      }
      this.socket = null;
      if (event.code === 4401) {
        this.auth.expire();
        return;
      }
      if (this.users > 0) {
        this.retry = setTimeout(() => this.users > 0 && !this.socket && !this.paused() && this.open(), RETRY_MS);
      }
    };
  }

  private paused(): boolean {
    return this.pausesWhenHidden && document.hidden;
  }

  private close(): void {
    if (this.retry) {
      clearTimeout(this.retry);
      this.retry = null;
    }
    const socket = this.socket;
    this.socket = null;
    socket?.close();
    this.connected.set(false);
  }
}
