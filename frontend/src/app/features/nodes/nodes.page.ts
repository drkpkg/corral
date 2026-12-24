import { ChangeDetectionStrategy, Component, DestroyRef, computed, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Router, RouterLink } from '@angular/router';

import { apiErrorMessage } from '../../core/api-error';
import { JoinOptions, JoinTicket, MemberKey } from '../../core/api-types';
import { ApiService } from '../../core/api.service';
import { AuthService } from '../../core/auth.service';
import { ClusterStore, NodeRow } from '../../core/cluster.store';
import { t } from '../../core/i18n';
import {
  formatCores,
  formatUsedOf,
  formatWhen,
  ingressStackName,
} from '../../shared/format';
import { CORRAL_UI, SparklineComponent, ToastService } from '../../shared/ui';
import { NodeCardComponent } from './node-card.component';

/**
 * The cluster's members: health, quorum, live lines per member, and each member's ingress
 * (ADR 0007), enabled from here. A new member is added from here too (ADR 0001): a join token,
 * shown once, and one command to run on the new server.
 */
@Component({
  selector: 'corral-nodes',
  imports: [FormsModule, RouterLink, NodeCardComponent, SparklineComponent, ...CORRAL_UI],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <corral-page-header [heading]="t().nodes.list.title" [description]="quorumLine()">
      @if (auth.can('admin')) {
        <button corralButton="primary" type="button" (click)="startAdd()">{{ t().nodes.list.add }}</button>
      }
    </corral-page-header>
    @if (error()) {
      <corral-alert tone="danger">{{ error() }}</corral-alert>
    }
    @if (join()?.pending?.length) {
      <section class="flex flex-col gap-2 rounded-panel border border-line bg-surface p-5" [attr.aria-label]="t().nodes.list.pendingJoins">
        <h2 class="text-section">{{ t().nodes.list.pendingJoins }}</h2>
        @for (pending of join()!.pending!; track pending.name) {
          <div class="flex flex-wrap items-center justify-between gap-2 text-small">
            <span><span class="font-mono">{{ pending.name }}</span> <span class="text-muted">· {{ t().nodes.list.tokenExpires(when(pending.expires_at)) }}</span></span>
            @if (auth.can('admin')) {
              <button corralButton size="sm" type="button" [busy]="busy() === 'revoke:' + pending.name" [disabled]="!!busy()"
                      (click)="revoke(pending.name)">{{ t().nodes.list.revoke }}</button>
            }
          </div>
        }
      </section>
    }
    @if (store.members()?.status === 'unknown') {
      <corral-alert tone="danger" [heading]="t().nodes.list.noMembersData">{{ store.members()!.reason }}</corral-alert>
    }

    <div class="grid gap-4 lg:grid-cols-2">
      @for (node of store.nodes(); track node.name) {
        <section class="flex flex-col gap-4 rounded-panel border border-line bg-surface p-5" [attr.aria-label]="t().nodes.list.nodeLabel(node.name)">
          <corral-node-card [node]="node" />
          @if (node.live?.status === 'ok') {
            <div class="grid gap-4 sm:grid-cols-3">
              <div class="flex flex-col gap-1">
                <span class="text-meta text-muted">{{ t().nodes.list.instancesCpu }}</span>
                <span class="text-small">{{ cores(node) }}</span>
                <corral-sparkline series="cpu" [values]="memberSeries(node.name, 'instances_cpu')" [max]="node.live!.threads ?? null"
                                  [label]="t().nodes.list.cpuOn(node.name)" />
              </div>
              <div class="flex flex-col gap-1">
                <span class="text-meta text-muted">{{ t().nodes.list.memory }}</span>
                <span class="text-small">{{ memory(node) }}</span>
                <corral-sparkline series="memory" [values]="memberSeries(node.name, 'memory_used')" [max]="node.live!.memory_total ?? null"
                                  [label]="t().nodes.list.memoryOn(node.name)" />
              </div>
              <div class="flex flex-col gap-1">
                <span class="text-meta text-muted">{{ t().nodes.list.network }}</span>
                @for (iface of interfaces(node); track iface) {
                  <code class="text-small">{{ iface }}</code>
                  <corral-net-chart [rx]="ifaceSeries(node.name, iface, 'rx')" [tx]="ifaceSeries(node.name, iface, 'tx')"
                                    [label]="t().nodes.list.networkOn(iface, node.name)" />
                } @empty {
                  <span class="text-small text-muted">{{ t().nodes.list.noPhysicalInterface }}</span>
                }
              </div>
            </div>
          }
          <div class="flex flex-wrap items-center justify-between gap-2 border-t border-line-soft pt-3 text-small">
            <span class="text-muted">{{ t().nodes.list.roles }} <span class="font-mono text-ink">{{ node.roles.join(', ') || t().common.none }}</span></span>
            @if (ingressOf(node.name); as ingress) {
              <span class="flex items-center gap-3">
                <a [routerLink]="['/stacks', ingress.name]" class="text-accent hover:underline">{{ t().nodes.list.ingress }}</a>
                <corral-status-pill kind="stack" [status]="ingress.status" />
                <a [href]="'/api/v1/cluster/members/' + node.name + '/ingress/ca.crt'" class="text-accent hover:underline">{{ t().nodes.list.rootCa }}</a>
              </span>
            } @else if (auth.can('admin')) {
              <button corralButton size="sm" type="button" [busy]="busy() === node.name" [disabled]="!!busy()"
                      (click)="enableIngress(node.name)">{{ busy() === node.name ? t().nodes.list.planning : t().nodes.list.enableIngress }}</button>
            } @else {
              <span class="text-muted">{{ t().nodes.list.noIngress }}</span>
            }
          </div>
        </section>
      }
    </div>

    <corral-dialog [heading]="ticket() ? t().nodes.join.heading(ticket()!.name) : t().nodes.list.add" [open]="adding()" [busy]="busy() === 'add'" (closed)="closeAdd()">
      @if (ticket(); as issued) {
        @if (joined()) {
          <corral-alert tone="success">{{ t().nodes.join.online(issued.name) }}</corral-alert>
        } @else {
          <p class="text-small">{{ t().nodes.join.runIt(join()?.incus_version ?? '') }}</p>
        }
        <div class="flex flex-col gap-1.5">
          <div class="flex items-center justify-between gap-2">
            <span class="text-small font-medium">{{ t().nodes.join.command }}</span>
            <button corralButton size="sm" type="button" (click)="copy(issued.command, t().nodes.join.commandCopied)">{{ t().common.copy }}</button>
          </div>
          <pre class="whitespace-pre-wrap break-all rounded-card border border-line bg-sunken p-3 font-mono text-meta">{{ issued.command }}</pre>
        </div>
        <div class="flex flex-col gap-1.5">
          <div class="flex items-center justify-between gap-2">
            <span class="text-small font-medium">{{ t().nodes.join.token }}</span>
            <button corralButton size="sm" type="button" (click)="copy(issued.token, t().nodes.join.tokenCopied)">{{ t().common.copy }}</button>
          </div>
          <p class="text-meta text-muted">{{ t().nodes.join.tokenOnce(when(issued.expires_at)) }}</p>
        </div>
        @if (!joined()) {
          <p class="text-meta text-muted">{{ t().nodes.join.waiting(issued.name) }}</p>
        }
        <div class="flex justify-end">
          <button corralButton type="button" (click)="adding.set(false)">{{ t().common.close }}</button>
        </div>
      } @else {
        @if (join()?.status === 'unknown') {
          <corral-alert tone="danger" [heading]="t().nodes.join.noClusterData">{{ join()!.reason }}</corral-alert>
        }
        @if (joinError()) {
          <corral-alert tone="danger">{{ joinError() }}</corral-alert>
        }
        <form ngNativeValidate class="flex flex-col gap-4" (ngSubmit)="add()">
          <corral-field [label]="t().nodes.join.name" controlId="join-name" [hint]="t().nodes.join.nameHint" [required]="true">
            <input corralControl id="join-name" name="name" class="font-mono" autocomplete="off" [(ngModel)]="newName" required />
          </corral-field>
          <corral-field [label]="t().nodes.join.address" controlId="join-address" [required]="true"
                        [hint]="t().nodes.join.addressHint">
            <input corralControl id="join-address" name="address" class="font-mono" autocomplete="off" [(ngModel)]="newAddress" required />
          </corral-field>
          @for (item of join()?.member_config ?? []; track keyOf(item)) {
            <corral-field [label]="t().nodes.join.keyLabel(item.key, item.entity === 'network', item.name)"
                          [controlId]="'join-' + keyOf(item)" [hint]="keyHint(item)">
              <input corralControl [id]="'join-' + keyOf(item)" [name]="keyOf(item)" class="font-mono" autocomplete="off"
                     [(ngModel)]="values[keyOf(item)]" />
            </corral-field>
          }
          <div class="flex justify-end gap-2" corralFormActions>
            <button corralButton type="button" [disabled]="busy() === 'add'" (click)="adding.set(false)">{{ t().common.cancel }}</button>
            <button corralButton="primary" type="submit" [busy]="busy() === 'add'"
                    [disabled]="!!busy() || !newName || !newAddress || join()?.status !== 'ok'">
              {{ busy() === 'add' ? t().nodes.join.creatingToken : t().nodes.join.createToken }}
            </button>
          </div>
        </form>
      }
    </corral-dialog>
  `,
})
export class NodesPage {
  protected readonly store = inject(ClusterStore);
  protected readonly auth = inject(AuthService);
  private readonly api = inject(ApiService);
  private readonly router = inject(Router);
  private readonly toasts = inject(ToastService);
  protected readonly busy = signal('');
  protected readonly error = signal('');
  protected readonly t = t;

  protected readonly quorumLine = computed(() => {
    const quorum = this.store.members()?.quorum;
    if (!quorum) {
      return '';
    }
    return t().nodes.list.quorum(quorum.online_voters, quorum.voters, quorum.tolerance);
  });

  protected readonly join = signal<JoinOptions | null>(null);
  protected readonly adding = signal(false);
  protected readonly ticket = signal<JoinTicket | null>(null);
  protected readonly joinError = signal('');
  protected readonly joined = computed(() => {
    const ticket = this.ticket();
    return !!ticket && this.store.nodes().some((n) => n.name === ticket.name && ['online', 'degraded'].includes(n.status));
  });
  protected newName = '';
  protected newAddress = '';
  protected values: Record<string, string> = {};

  constructor() {
    const destroy = inject(DestroyRef);
    destroy.onDestroy(this.store.acquire());
    void this.loadJoin();
    // While a ticket is open, the new member is watched more closely than the store's refresh.
    const timer = setInterval(() => {
      if (this.ticket() && !this.joined()) {
        void this.store.refresh();
      }
    }, 3000);
    destroy.onDestroy(() => clearInterval(timer));
  }

  private async loadJoin(): Promise<void> {
    try {
      this.join.set(await this.api.joinOptions());
    } catch (error) {
      this.join.set({ status: 'unknown', reason: apiErrorMessage(error, t().nodes.join.readFailed) });
    }
  }

  protected keyOf(item: MemberKey): string {
    return `${item.entity}/${item.name}/${item.key}`;
  }

  protected keyHint(item: MemberKey): string {
    if (item.key === 'source') {
      return t().nodes.join.sourceHint;
    }
    return item.default ? t().nodes.join.defaultHint(item.default) : t().nodes.join.emptyHint;
  }

  protected startAdd(): void {
    this.ticket.set(null);
    this.joinError.set('');
    this.newName = '';
    this.newAddress = '';
    this.values = Object.fromEntries((this.join()?.member_config ?? []).map((k) => [this.keyOf(k), k.default]));
    this.adding.set(true);
    void this.loadJoin().then(() => {
      if (!this.ticket()) {
        this.values = Object.fromEntries((this.join()?.member_config ?? []).map((k) => [this.keyOf(k), k.default]));
      }
    });
  }

  protected closeAdd(): void {
    this.adding.set(false);
    this.ticket.set(null);
    void this.loadJoin();
  }

  protected async add(): Promise<void> {
    this.busy.set('add');
    this.joinError.set('');
    try {
      const member_config = (this.join()?.member_config ?? []).map((k) => ({
        entity: k.entity, name: k.name, key: k.key, value: (this.values[this.keyOf(k)] ?? '').trim(),
      }));
      this.ticket.set(await this.api.addMember({ name: this.newName.trim(), address: this.newAddress.trim(), member_config }));
    } catch (error) {
      this.joinError.set(apiErrorMessage(error, t().nodes.join.createFailed));
    } finally {
      this.busy.set('');
    }
  }

  protected async revoke(name: string): Promise<void> {
    this.busy.set(`revoke:${name}`);
    this.error.set('');
    try {
      await this.api.revokeJoin(name);
      this.toasts.show(t().nodes.join.revoked(name), 'info');
    } catch (error) {
      this.error.set(apiErrorMessage(error, t().nodes.join.revokeFailed));
    } finally {
      // Busy through the read: until then the revoked token is still listed.
      await this.loadJoin();
      this.busy.set('');
    }
  }

  protected async copy(text: string, done: string): Promise<void> {
    await navigator.clipboard.writeText(text);
    this.toasts.show(done, 'info');
  }

  protected when(value: string): string {
    return formatWhen(value);
  }

  protected ingressOf(member: string) {
    const name = ingressStackName(member);
    return this.store.stacks().find((s) => s.role === 'ingress' && s.name === name);
  }

  protected async enableIngress(member: string): Promise<void> {
    this.busy.set(member);
    this.error.set('');
    try {
      const plan = await this.api.enableIngress(member);
      this.toasts.show(t().nodes.list.ingressPlanReady(member), 'info');
      await this.router.navigate(['/plans', plan.id]);
    } catch (error) {
      this.error.set(apiErrorMessage(error, t().nodes.list.enableIngressFailed));
    } finally {
      this.busy.set('');
    }
  }

  protected memberSeries(member: string, field: 'instances_cpu' | 'memory_used'): (number | null)[] {
    return this.store.monitor.samples().map((s) => {
      const m = s.members[member];
      return m && m.status === 'ok' ? (m[field] ?? null) : null;
    });
  }

  protected ifaceSeries(member: string, iface: string, direction: 'rx' | 'tx'): (number | null)[] {
    return this.store.monitor.samples().map((s) => s.members[member]?.network?.[iface]?.[direction] ?? null);
  }

  protected interfaces(node: NodeRow): string[] {
    return Object.keys(node.live?.network ?? {}).sort();
  }

  protected cores(node: NodeRow): string {
    return t().nodes.list.threads(formatCores(node.live?.instances_cpu ?? null, node.live?.threads ?? null));
  }

  protected memory(node: NodeRow): string {
    const u = formatUsedOf(node.live?.memory_used ?? null, node.live?.memory_total ?? null);
    return `${u.value} ${u.of}`;
  }
}
