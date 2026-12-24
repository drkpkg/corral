import { ChangeDetectionStrategy, Component, DestroyRef, inject, signal } from '@angular/core';
import { RouterLink, RouterLinkActive, RouterOutlet } from '@angular/router';

import { AuthService } from '../core/auth.service';
import { startClock } from '../core/clock';
import { ConnectionService } from '../core/connection.service';
import { Messages, t } from '../core/i18n';
import { formatAbsolute } from '../shared/format';
import { CORRAL_UI, ToastsComponent } from '../shared/ui';

interface NavItem {
  readonly path: string;
  readonly label: keyof Messages['shell']['nav'];
  readonly exact: boolean;
  /** An inline stroke icon: SVG path data on a 20×20 grid. */
  readonly icon: string;
}

const NAV: NavItem[] = [
  { path: '/', label: 'dashboard', exact: true, icon: 'M3 3h6v8H3zM11 3h6v5h-6zM11 10h6v7h-6zM3 13h6v4H3z' },
  { path: '/map', label: 'map', exact: false, icon: 'M3 3h5v4H3zM12 3h5v4h-5zM7.5 13h5v4h-5zM5.5 7v2.5h9V7M10 9.5V13' },
  { path: '/instances', label: 'instances', exact: false, icon: 'M3 4h14v5H3zM3 11h14v5H3zM6 6.5h.01M6 13.5h.01' },
  { path: '/nodes', label: 'nodes', exact: false, icon: 'M4 3h12v14H4zM7 7h6M7 10h6M7 13h3' },
  { path: '/storage', label: 'storage', exact: false, icon: 'M4 5c0-1.1 2.7-2 6-2s6 .9 6 2-2.7 2-6 2-6-.9-6-2zM4 5v10c0 1.1 2.7 2 6 2s6-.9 6-2V5M4 10c0 1.1 2.7 2 6 2s6-.9 6-2' },
  { path: '/backups', label: 'backups', exact: false, icon: 'M3 3h14v4H3zM4 7v10h12V7M8 10.5h4' },
  { path: '/images', label: 'images', exact: false, icon: 'M10 3a7 7 0 1 0 0 14 7 7 0 0 0 0-14zM10 8a2 2 0 1 0 0 4 2 2 0 0 0 0-4z' },
  { path: '/stacks', label: 'stacks', exact: false, icon: 'M10 3l7 4-7 4-7-4zM3 11l7 4 7-4M3 14.5l7 4 7-4' },
  { path: '/activity', label: 'activity', exact: false, icon: 'M3 10h3l2-5 4 10 2-5h3' },
  { path: '/settings', label: 'settings', exact: false, icon: 'M10 7a3 3 0 1 0 0 6 3 3 0 0 0 0-6zM10 2v2M10 16v2M2 10h2M16 10h2M4.3 4.3l1.4 1.4M14.3 14.3l1.4 1.4M4.3 15.7l1.4-1.4M14.3 5.7l1.4-1.4' },
];

/**
 * The signed-in shell (docs/design.md, "Dashboard"): a brand sidebar with the sections and who
 * is signed in, and the view beside it. Below the sidebar's width the two stack. It also holds
 * the one connection banner (docs/design.md, "Connection") and the clock that makes ages count.
 */
@Component({
  selector: 'corral-layout',
  imports: [RouterOutlet, RouterLink, RouterLinkActive, ToastsComponent, ...CORRAL_UI],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="flex min-h-dvh flex-wrap bg-canvas">
      <nav [attr.aria-label]="t().shell.nav.main"
           class="flex max-w-full flex-[1_1_220px] flex-col gap-1 bg-brand px-3 py-5 lg:sticky lg:top-0 lg:h-dvh lg:max-w-60">
        <a routerLink="/" class="mb-4 flex items-center gap-2 px-2 text-on-brand">
          <corral-logo onBrand class="size-9" />
          <span class="text-section font-bold">corral</span>
        </a>
        <div class="flex flex-wrap gap-1 lg:flex-col">
          @for (item of nav; track item.path) {
            <a [routerLink]="item.path" routerLinkActive="bg-brand-strong font-medium text-on-brand"
               [routerLinkActiveOptions]="{ exact: item.exact }" ariaCurrentWhenActive="page"
               class="group flex h-10 items-center gap-2.5 rounded-control px-3 text-body text-on-brand-muted transition-colors duration-[120ms] hover:bg-brand-strong hover:text-on-brand">
              <svg viewBox="0 0 20 20" class="size-5 shrink-0 group-aria-[current=page]:text-mark" aria-hidden="true">
                <path [attr.d]="item.icon" class="fill-none stroke-current" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" />
              </svg>
              {{ t().shell.nav[item.label] }}
            </a>
          }
        </div>
        <div class="mt-auto flex flex-col gap-2 border-t border-brand-strong px-3 pt-4">
          @if (auth.me(); as me) {
            <span class="truncate font-mono text-meta text-on-brand-muted" [title]="me.principal">{{ me.principal }}</span>
            <span class="text-meta text-on-brand-muted">{{ roleLabel(me.role) }}</span>
          }
          <corral-language-switch onBrand />
          <button type="button" (click)="signOut()" [disabled]="leaving()"
                  class="h-9 rounded-control border border-on-brand-muted px-3 text-left text-small text-on-brand hover:bg-brand-strong">
            {{ leaving() ? t().shell.signingOut : t().shell.signOut }}
          </button>
        </div>
      </nav>
      <div class="flex min-w-0 max-w-full flex-[999_1_560px] flex-col">
        @if (connection.lost()) {
          <corral-alert tone="danger" [heading]="t().shell.connection.lost" class="sticky top-0 z-30 mx-4 mt-4 shadow-raised sm:mx-8">
            <span>{{ t().shell.connection.detail(lastAnswer()) }}</span>
            <button corralButton size="sm" type="button" class="ml-auto" [busy]="connection.checking()" [disabled]="connection.checking()" (click)="connection.check()">
              {{ connection.checking() ? t().shell.connection.checking : t().common.retry }}
            </button>
          </corral-alert>
        }
        <!-- Each view's host element is the outlet's sibling: its sections get the gap. -->
        <main class="min-w-0 px-4 py-6 sm:px-8 [&>*:not(router-outlet)]:flex [&>*:not(router-outlet)]:flex-col [&>*:not(router-outlet)]:gap-5">
          <router-outlet />
        </main>
      </div>
    </div>
    <corral-toasts />
  `,
})
export class LayoutComponent {
  protected readonly auth = inject(AuthService);
  protected readonly connection = inject(ConnectionService);
  protected readonly nav = NAV;
  protected readonly leaving = signal(false);
  protected readonly t = t;

  constructor() {
    inject(DestroyRef).onDestroy(startClock());
  }

  /** The banner is a live region, so it shows a fixed time: an age would be read out again each time it counts. */
  protected lastAnswer(): string {
    const at = this.connection.lastAnswerAt();
    return at === null ? '' : formatAbsolute(at);
  }

  protected roleLabel(role: string): string {
    return t().shell.roles[role] ?? role;
  }

  protected async signOut(): Promise<void> {
    this.leaving.set(true);
    await this.auth.logout();
  }
}
