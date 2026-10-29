import { ChangeDetectionStrategy, Component, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Router } from '@angular/router';

import { apiErrorMessage } from '../../core/api-error';
import { AuthService } from '../../core/auth.service';
import { t } from '../../core/i18n';
import { CORRAL_UI } from '../../shared/ui';

/**
 * The sign-in form. The password goes to corral over HTTPS, which checks it against the KDC and
 * its keytab (ADR 0011); the page keeps nothing but the CSRF token it gets back.
 */
@Component({
  selector: 'corral-login',
  imports: [FormsModule, ...CORRAL_UI],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <main class="flex min-h-dvh items-center justify-center bg-canvas px-4">
      <div class="flex w-full max-w-sm flex-col gap-6">
        <div class="flex items-center justify-center gap-2">
          <corral-logo class="size-12" />
          <span class="text-title font-bold text-brand">corral</span>
        </div>
        <form ngNativeValidate class="flex flex-col gap-4 rounded-panel border border-line bg-surface p-6" (ngSubmit)="submit()">
          <div>
            <h1 class="text-section">{{ t().shell.login.title }}</h1>
            <p class="text-small text-muted">{{ t().shell.login.subtitle }}</p>
          </div>
          <corral-field [label]="t().shell.login.username" controlId="username">
            <input corralControl id="username" name="username" autocomplete="username" required
                   [(ngModel)]="username" />
          </corral-field>
          <corral-field [label]="t().shell.login.password" controlId="password">
            <input corralControl id="password" name="password" type="password" autocomplete="current-password"
                   required [(ngModel)]="password" />
          </corral-field>
          @if (error()) {
            <corral-alert tone="danger">{{ error() }}</corral-alert>
          }
          <button corralButton="primary" type="submit" [busy]="busy()" [disabled]="busy() || !username || !password">
            {{ busy() ? t().shell.login.submitting : t().shell.login.submit }}
          </button>
        </form>
        <corral-language-switch class="self-center" />
      </div>
    </main>
  `,
})
export class LoginPage {
  private readonly auth = inject(AuthService);
  private readonly router = inject(Router);

  protected username = '';
  protected password = '';
  protected readonly busy = signal(false);
  protected readonly error = signal('');
  protected readonly t = t;

  protected async submit(): Promise<void> {
    this.busy.set(true);
    this.error.set('');
    try {
      await this.auth.login(this.username.trim(), this.password);
      this.password = '';
      await this.router.navigate(['/']);
    } catch (error) {
      this.error.set(apiErrorMessage(error, t().shell.login.failed));
    } finally {
      this.busy.set(false);
    }
  }
}
