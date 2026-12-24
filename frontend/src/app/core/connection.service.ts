import { HttpClient } from '@angular/common/http';
import { Injectable, inject, signal } from '@angular/core';
import { firstValueFrom } from 'rxjs';

const PROBE_MS = 5000;
/** Cheap, and a 401 from it never signs anyone out (csrf.interceptor.ts). */
const PROBE = '/api/v1/auth/me';

/**
 * Whether corral answers (docs/design.md, "Connection"). The interceptor reports every API call:
 * one that corral did not answer sets `lost`, and any answer, an error included, clears it. While
 * lost, corral is asked again every 5 s, so a page with no reads of its own also recovers.
 */
@Injectable({ providedIn: 'root' })
export class ConnectionService {
  private readonly http = inject(HttpClient);

  readonly lost = signal(false);
  /** When corral last answered: what is on screen is at least this old. */
  readonly lastAnswerAt = signal<number | null>(null);
  /** Counts the times the connection came back; whoever holds data reads it again. */
  readonly restored = signal(0);
  readonly checking = signal(false);

  private timer: ReturnType<typeof setInterval> | null = null;

  answered(): void {
    this.lastAnswerAt.set(Date.now());
    if (!this.lost()) {
      return;
    }
    this.lost.set(false);
    this.restored.update((n) => n + 1);
    if (this.timer) {
      clearInterval(this.timer);
      this.timer = null;
    }
  }

  unreachable(): void {
    if (this.lost()) {
      return;
    }
    this.lost.set(true);
    this.timer = setInterval(() => void this.probe(), PROBE_MS);
  }

  /** Asks now, for the banner's button. Only this one shows as busy: the banner is a live region. */
  async check(): Promise<void> {
    if (this.checking()) {
      return;
    }
    this.checking.set(true);
    try {
      await this.probe();
    } finally {
      this.checking.set(false);
    }
  }

  /** Asks once; the interceptor hears the answer. */
  private async probe(): Promise<void> {
    try {
      await firstValueFrom(this.http.get(PROBE));
    } catch {
      // Unreachable still, or an answer that is an error: the interceptor has told them apart.
    }
  }
}
