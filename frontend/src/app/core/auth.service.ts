import { HttpClient } from '@angular/common/http';
import { Injectable, computed, inject, signal } from '@angular/core';
import { Router } from '@angular/router';
import { firstValueFrom } from 'rxjs';

import { Me, Role } from './api-types';

const ORDER: Role[] = ['viewer', 'operator', 'admin'];

/**
 * Who is signed in. The credential is the HttpOnly session cookie, which the page never sees;
 * what the page keeps is the CSRF token every write must carry (ADR 0011). It lives in memory
 * only, and /auth/me hands it back after a reload.
 */
@Injectable({ providedIn: 'root' })
export class AuthService {
  private readonly http = inject(HttpClient);
  private readonly router = inject(Router);

  readonly me = signal<Me | null>(null);
  readonly checked = signal(false);
  readonly signedIn = computed(() => this.me() !== null);

  csrfToken(): string | null {
    return this.me()?.csrf_token ?? null;
  }

  can(role: Role): boolean {
    const mine = this.me()?.role;
    return mine != null && ORDER.indexOf(mine) >= ORDER.indexOf(role);
  }

  /** Asks the server once whether this browser has a session. */
  async restore(): Promise<boolean> {
    if (this.checked()) {
      return this.signedIn();
    }
    try {
      this.me.set(await firstValueFrom(this.http.get<Me>('/api/v1/auth/me')));
    } catch {
      this.me.set(null);
    } finally {
      this.checked.set(true);
    }
    return this.signedIn();
  }

  async login(username: string, password: string): Promise<void> {
    const answer = await firstValueFrom(
      this.http.post<Me>('/api/v1/auth/login', { username, password }),
    );
    this.me.set({ ...answer, method: 'session' });
    this.checked.set(true);
  }

  async logout(): Promise<void> {
    try {
      await firstValueFrom(this.http.post('/api/v1/auth/logout', {}));
    } finally {
      this.expire();
    }
  }

  /** The session is gone (expired, or signed out elsewhere): back to the form. */
  expire(): void {
    this.me.set(null);
    this.checked.set(true);
    void this.router.navigate(['/login']);
  }
}
