import { ChangeDetectionStrategy, Component, computed, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';

import { apiErrorMessage } from '../../core/api-error';
import { Cluster, PoolsView, TrustView } from '../../core/api-types';
import { ApiService } from '../../core/api.service';
import { AuthService } from '../../core/auth.service';
import { t } from '../../core/i18n';
import { formatAbsolute } from '../../shared/format';
import { CORRAL_UI, Pages } from '../../shared/ui';

/**
 * The cluster's settings. Where stacks go (pool and network) is editable by an admin, and is
 * checked against Incus before it is stored (ADR 0014). The domain and the ingress ports are
 * shown: changing the domain is a plan of its own that comes with PLAN 4.4 (ADR 0013).
 */
@Component({
  selector: 'corral-settings',
  imports: [FormsModule, ...CORRAL_UI],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <corral-page-header [heading]="t().settings.title" />

    @if (cluster(); as c) {
      <div class="grid gap-4 lg:grid-cols-2">
        <corral-card [heading]="t().settings.stacksIngress">
          <form ngNativeValidate class="flex flex-col gap-4" (ngSubmit)="save()">
            <corral-field [label]="t().settings.stackPool" controlId="stack-pool"
                          [hint]="t().settings.stackPoolHint">
              <select corralControl id="stack-pool" name="pool" [(ngModel)]="pool" [disabled]="!auth.can('admin')">
                @for (name of poolNames(); track name) {
                  <option [value]="name">{{ name }}</option>
                }
              </select>
            </corral-field>
            <corral-field [label]="t().settings.ingressTls" controlId="ingress-tls"
                          [hint]="t().settings.ingressTlsHint">
              <select corralControl id="ingress-tls" name="tls" [(ngModel)]="tls" [disabled]="!auth.can('admin')">
                <option value="">{{ t().settings.tlsUnset }}</option>
                <option value="internal">{{ t().settings.tlsInternal }}</option>
              </select>
            </corral-field>
            <corral-field [label]="t().settings.stackNetwork" controlId="stack-network"
                          [hint]="t().settings.stackNetworkHint">
              <input corralControl id="stack-network" name="network" [(ngModel)]="network"
                     [disabled]="!auth.can('admin')" />
            </corral-field>
            @if (message()) {
              <corral-alert tone="success">{{ message() }}</corral-alert>
            }
            @if (error()) {
              <corral-alert tone="danger">{{ error() }}</corral-alert>
            }
            @if (auth.can('admin')) {
              <div>
                <button corralButton="primary" type="submit" [disabled]="busy()">{{ t().common.save }}</button>
              </div>
            } @else {
              <p class="text-small text-muted">{{ t().settings.adminOnly }}</p>
            }
          </form>
        </corral-card>

        <corral-card [heading]="t().settings.cluster">
          <dl class="flex flex-col gap-3 text-small">
            <div>
              <dt class="text-meta text-muted uppercase">{{ t().settings.domain }}</dt>
              <dd><code>{{ c.domain ?? t().settings.notSet }}</code></dd>
            </div>
            <div>
              <dt class="text-meta text-muted uppercase">{{ t().settings.ingressPorts }}</dt>
              <dd><code>{{ c.ingress.http_port }} / {{ c.ingress.https_port }}</code></dd>
            </div>
            <div>
              <dt class="text-meta text-muted uppercase">{{ t().settings.members }}</dt>
              @for (address of c.addresses; track address) {
                <dd><code>{{ address }}</code></dd>
              }
            </div>
            <div>
              <dt class="text-meta text-muted uppercase">{{ t().settings.clusterCertificate }}</dt>
              <dd><code class="break-all">{{ c.server_certificate_sha256 }}</code></dd>
            </div>
            <div>
              <dt class="text-meta text-muted uppercase">{{ t().settings.registered }}</dt>
              <dd>{{ c.registered_by }}</dd>
            </div>
          </dl>
        </corral-card>
      </div>

      @if (trust(); as view) {
        <corral-card [heading]="t().settings.trust" [padded]="false"
                     [tip]="t().settings.trustTip">
          @if (view.status === 'unknown') {
            <p class="px-5 py-4 text-small text-unknown">{{ t().common.noDataReason(view.reason ?? '') }}</p>
          }
          <ul class="divide-y divide-line-soft">
            @for (cert of certPages.items(); track cert.fingerprint) {
              <li class="flex flex-wrap items-center gap-3 px-5 py-3">
                <div class="flex min-w-0 flex-1 flex-col">
                  <span class="flex flex-wrap items-center gap-2">
                    <strong class="font-mono text-small">{{ cert.name }}</strong>
                    <corral-badge tone="neutral">{{ cert.type }}</corral-badge>
                    @if (cert.corral) { <corral-badge tone="accent">corral</corral-badge> }
                    @if (cert.type === 'client') {
                      @if (cert.restricted) {
                        <corral-badge tone="info">{{ t().settings.projects(cert.projects.join(', ') || t().common.none) }}</corral-badge>
                      } @else if (!cert.corral) {
                        <corral-badge tone="warning">{{ t().settings.unrestricted }}</corral-badge>
                      }
                    }
                  </span>
                  <span class="font-mono text-meta text-muted break-all">{{ cert.fingerprint }}</span>
                </div>
                <span class="text-meta text-muted">{{ t().settings.expires(absolute(cert.expires_at)) }}</span>
              </li>
            }
          </ul>
          <corral-pager [pages]="certPages" [label]="t().settings.certPages" />
        </corral-card>
      }
    } @else if (error()) {
      <corral-alert tone="danger">{{ error() }}</corral-alert>
    } @else {
      <p class="text-small text-muted">{{ t().common.loading }}</p>
    }
  `,
})
export class SettingsPage {
  private readonly api = inject(ApiService);
  protected readonly auth = inject(AuthService);
  protected readonly t = t;

  protected readonly cluster = signal<Cluster | null>(null);
  protected readonly poolNames = signal<string[]>([]);
  protected readonly busy = signal(false);
  protected readonly error = signal('');
  protected readonly message = signal('');
  protected readonly trust = signal<TrustView | null>(null);
  protected readonly certPages = new Pages(computed(() => this.trust()?.certificates ?? []));
  protected pool = '';
  protected network = '';
  protected tls = '';

  constructor() {
    void this.load();
  }

  private async load(): Promise<void> {
    try {
      const [cluster, pools] = await Promise.all([this.api.cluster(), this.api.pools()]);
      this.cluster.set(cluster);
      this.poolNames.set(names(pools, cluster.stack_pool));
      this.pool = cluster.stack_pool ?? '';
      this.network = cluster.stack_network ?? '';
      this.tls = cluster.ingress_tls ?? '';
      if (this.auth.can('admin')) {
        this.trust.set(await this.api.certificates());
      }
    } catch (error) {
      this.error.set(apiErrorMessage(error, t().settings.readFailed));
    }
  }

  protected absolute(at: string | null): string {
    return formatAbsolute(at);
  }

  protected async save(): Promise<void> {
    this.busy.set(true);
    this.error.set('');
    this.message.set('');
    try {
      const cluster = await this.api.updateSettings({
        stack_pool: this.pool,
        stack_network: this.network.trim(),
        ...(this.tls ? { ingress_tls: this.tls } : {}),
      });
      this.cluster.set(cluster);
      this.message.set(t().settings.saved);
    } catch (error) {
      this.error.set(apiErrorMessage(error, t().settings.saveFailed));
    } finally {
      this.busy.set(false);
    }
  }
}

function names(pools: PoolsView, current: string | null): string[] {
  const listed = new Set((pools.pools ?? []).map((p) => p.pool));
  if (current) {
    listed.add(current);
  }
  return [...listed].sort();
}
