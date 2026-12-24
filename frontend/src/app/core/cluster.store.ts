import { Injectable, computed, effect, inject, signal, untracked } from '@angular/core';

import { apiErrorMessage, isUnreachable } from './api-error';
import {
  Cluster,
  InventoryInstance,
  InventoryView,
  LeftCopy,
  MembersView,
  MonitorInstance,
  MonitorMember,
  Stack,
  WarningsView,
} from './api-types';
import { ApiService } from './api.service';
import { ConnectionService } from './connection.service';
import { t } from './i18n';
import { MonitorService } from './monitor.service';

const REFRESH_MS = 15000;
const UNITS: Record<string, number> = {
  B: 1, KB: 1e3, MB: 1e6, GB: 1e9, TB: 1e12,
  KiB: 2 ** 10, MiB: 2 ** 20, GiB: 2 ** 30, TiB: 2 ** 40,
};

/** "8GiB" → bytes; null when it is not a size. */
export function parseSize(text: string | undefined): number | null {
  const match = /^\s*(\d+(?:\.\d+)?)\s*([A-Za-z]*)\s*$/.exec(text ?? '');
  if (!match) {
    return null;
  }
  const unit = UNITS[match[2] || 'B'];
  return unit ? Number(match[1]) * unit : null;
}

export interface InstanceRow {
  readonly key: string;
  readonly inventory: InventoryInstance;
  readonly live: MonitorInstance | null;
  readonly cpuPercent: number | null;
  readonly memoryUsed: number | null;
  readonly memoryLimit: number | null;
  readonly unlimitedMemory: boolean;
  readonly addresses: string[];
}

export interface NodeRow {
  readonly name: string;
  readonly status: string;           // online | offline | evacuated | degraded | unknown
  readonly roles: string[];
  readonly groups: string[];
  readonly live: MonitorMember | null;
  readonly cpuShare: number | null;
  readonly ramShare: number | null;
  readonly diskShare: number | null;
  readonly instances: number;
  readonly running: number;
  readonly message: string;
}

/**
 * What several views show at once (docs/design.md, "Dashboard"): the cluster, its members, every
 * instance and every stack, read every 15 s while a view holds it, joined with the live monitor
 * (ADR 0016). Unknown stays null all the way to the screen, and so does a figure from a sample
 * that is too old: `stale` keeps the totals for a greyed card, and the rows lose theirs.
 */
@Injectable({ providedIn: 'root' })
export class ClusterStore {
  private readonly api = inject(ApiService);
  private readonly connection = inject(ConnectionService);
  readonly monitor = inject(MonitorService);

  readonly cluster = signal<Cluster | null>(null);
  readonly members = signal<MembersView | null>(null);
  readonly inventory = signal<InventoryView | null>(null);
  readonly stacks = signal<Stack[]>([]);
  /** Temporary copies that no stack of the list can tell of. */
  readonly copiesLeft = signal<LeftCopy[]>([]);
  readonly warnings = signal<WarningsView | null>(null);
  readonly loadedAt = signal<number | null>(null);
  readonly error = signal('');
  readonly latest = this.monitor.latest;
  readonly sampleAt = this.monitor.sampleAt;
  readonly stale = this.monitor.stale;
  /** The latest sample while it is recent enough to stand for now. */
  private readonly fresh = computed(() => (this.stale() ? null : this.latest()));

  private users = 0;
  private timer: ReturnType<typeof setInterval> | null = null;
  private releaseMonitor: (() => void) | null = null;

  constructor() {
    effect(() => {
      if (this.connection.restored() > 0 && this.users > 0) {
        untracked(() => void this.refresh());
      }
    });
  }

  acquire(): () => void {
    this.users += 1;
    if (this.users === 1) {
      this.releaseMonitor = this.monitor.acquire();
      void this.refresh();
      this.timer = setInterval(() => void this.refresh(), REFRESH_MS);
    }
    let released = false;
    return () => {
      if (released) {
        return;
      }
      released = true;
      this.users -= 1;
      if (this.users === 0) {
        if (this.timer) {
          clearInterval(this.timer);
        }
        this.timer = null;
        this.releaseMonitor?.();
        this.releaseMonitor = null;
      }
    };
  }

  async refresh(): Promise<void> {
    try {
      const [cluster, members, inventory, stacks, warnings] = await Promise.all([
        this.api.cluster(),
        this.api.members(),
        this.api.inventory(),
        this.api.stacks(),
        this.api.warnings(),
      ]);
      this.warnings.set(warnings);
      this.cluster.set(cluster);
      this.members.set(members);
      this.inventory.set(inventory);
      this.stacks.set(stacks.stacks);
      this.copiesLeft.set(stacks.copies_left);
      this.loadedAt.set(Date.now());
      this.error.set('');
    } catch (error) {
      // With no connection the shell's banner says so, once for every page.
      this.error.set(isUnreachable(error) ? '' : apiErrorMessage(error, t().dashboard.readFailed));
    }
  }

  readonly instanceRows = computed<InstanceRow[]>(() => {
    const live = this.fresh()?.instances ?? {};
    return (this.inventory()?.instances ?? []).map((inventory) => {
      const key = `${inventory.project}/${inventory.name}`;
      const sample = inventory.status === 'Running' ? (live[key] ?? null) : null;
      const limit = parseSize(inventory.limits['limits.memory']);
      return {
        key,
        inventory,
        live: sample,
        cpuPercent:
          sample?.cpu != null && sample.cpus ? (sample.cpu / sample.cpus) * 100 : null,
        memoryUsed: sample?.memory_used ?? null,
        memoryLimit: limit ?? null,
        unlimitedMemory: limit === null,
        addresses: sample?.addresses ?? [],
      };
    });
  });

  readonly nodes = computed<NodeRow[]>(() => {
    const sample = this.fresh();
    const rows = this.instanceRows();
    return (this.members()?.members ?? []).map((member) => {
      const live = sample?.members[member.name] ?? null;
      const ok = live && live.status === 'ok' ? live : null;
      const cpuShare =
        ok?.instances_cpu != null && ok.threads ? ok.instances_cpu / ok.threads : null;
      const ramShare =
        ok?.memory_used != null && ok.memory_total ? ok.memory_used / ok.memory_total : null;
      const pools = Object.values(ok?.pools ?? {}).filter((p) => p.size);
      const diskShare = pools.length
        ? Math.max(...pools.map((p) => (p.used ?? 0) / (p.size as number)))
        : null;
      const raw = (member.status ?? '').toLowerCase();
      let status = raw || 'unknown';
      if (raw === 'online' && live?.status === 'unknown') {
        status = 'unknown';
      } else if (raw === 'online' && [ramShare, diskShare].some((s) => s != null && s >= 0.9)) {
        status = 'degraded';      // online, with a critical threshold crossed
      }
      const mine = rows.filter((r) => r.inventory.member === member.name);
      return {
        name: member.name,
        status,
        roles: member.roles,
        groups: member.groups,
        live,
        cpuShare,
        ramShare,
        diskShare,
        instances: mine.length,
        running: mine.filter((r) => r.inventory.status === 'Running').length,
        message: member.message,
      };
    });
  });

  /** The cluster's totals: sums over the members that answered, and who did not. */
  readonly capacity = computed(() => {
    const members = Object.entries(this.latest()?.members ?? {});
    const answered = members.filter(([, m]) => m.status === 'ok');
    const missing = members.filter(([, m]) => m.status !== 'ok').map(([name]) => name);
    const sum = (pick: (m: MonitorMember) => number | null | undefined) => {
      const values = answered.map(([, m]) => pick(m));
      return values.every((v) => v != null) && values.length
        ? values.reduce((a, b) => (a as number) + (b as number), 0)
        : null;
    };
    const pools = answered.flatMap(([, m]) => Object.values(m.pools ?? {}));
    const network = answered.flatMap(([, m]) => Object.values(m.network ?? {}));
    const all = (values: (number | null)[]) =>
      values.length && values.every((v) => v != null)
        ? (values as number[]).reduce((a, b) => a + b, 0)
        : null;
    return {
      reporting: answered.length,
      total: members.length,
      missing,
      cpu: sum((m) => m.instances_cpu),
      threads: sum((m) => m.threads),
      memoryUsed: sum((m) => m.memory_used),
      memoryTotal: sum((m) => m.memory_total),
      storageUsed: pools.length ? all(pools.map((p) => p.used ?? null)) : null,
      storageTotal: pools.length ? all(pools.map((p) => p.size ?? null)) : null,
      rx: network.length ? all(network.map((n) => n.rx)) : null,
      tx: network.length ? all(network.map((n) => n.tx)) : null,
    };
  });

  /** The member totals' rx and tx over the kept samples, for the dashboard's line. */
  networkSeries(direction: 'rx' | 'tx'): (number | null)[] {
    return this.monitor.samples().map((sample) => {
      const values = Object.values(sample.members)
        .filter((m) => m.status === 'ok')
        .flatMap((m) => Object.values(m.network ?? {}).map((n) => n[direction]));
      return values.length && values.every((v) => v != null)
        ? (values as number[]).reduce((a, b) => a + b, 0)
        : null;
    });
  }
}
