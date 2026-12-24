import { InventoryInstance, InventoryNetwork, Stack } from '../../core/api-types';
import { t } from '../../core/i18n';
import { Shape, Tone, present } from '../../shared/ui/status-pill.component';

/**
 * The cluster map's geometry (docs/design.md, "Mapa"), a pure function of what the panel already
 * reads. Containment is fixed by the domain, so the layout is too: a column per member, inside it
 * the stacks (the ingress first, then by name) and last the instances no stack owns. Nothing is
 * random and nothing depends on the previous drawing, so a refresh moves nothing that did not
 * change.
 */

export const MARGIN = 24;
export const COLUMN_WIDTH = 304;
export const COLUMN_GAP = 64;
const LANE_HEADER = 30;
const HOST_HEIGHT = 28;
const HOST_GAP = 8;
const LANE_BOTTOM = 40;
export const MEMBER_HEADER = 76;
const GROUP_INSET = 12;
export const GROUP_HEADER = 32;
const GROUP_GAP = 12;
export const NODE_HEIGHT = 58;
const NODE_GAP = 8;
const MEMBER_BOTTOM = 14;
/** Characters that fit a node's or a pill's line at the text sizes the page uses. */
const NODE_CHARS = 26;
const META_CHARS = 36;
const HOST_CHARS = 34;
const GROUP_CHARS = 22;

export interface MapMember {
  readonly name: string;
  /** NodeRow's status: online | offline | evacuated | degraded | unknown. */
  readonly status: string;
  /** Shares 0..1 of the member's threads and memory; null when not measured. */
  readonly cpu?: number | null;
  readonly ram?: number | null;
}

/** What the live monitor read of an instance. */
export interface InstanceUsage {
  /** Share 0..1 of its CPU limit; null when not measured. */
  readonly cpu: number | null;
  /** Share 0..1 of its memory limit; null when not measured or without a limit. */
  readonly memory: number | null;
  /** Memory has no limit: nothing to measure a share against. */
  readonly unlimited?: boolean;
  readonly addresses: readonly string[];
}

export interface MapFilter {
  readonly project: string | null;
  readonly member: string | null;
  readonly unmanaged: boolean;
}

export interface MapInput {
  readonly members: readonly MapMember[];
  readonly instances: readonly InventoryInstance[];
  readonly stacks: readonly Stack[];
  readonly networks: readonly InventoryNetwork[] | null;
  /** By `project/name`; absent when not measured. */
  readonly usage?: Readonly<Record<string, InstanceUsage>>;
  readonly filter: MapFilter;
}

export interface Box {
  readonly x: number;
  readonly y: number;
  readonly w: number;
  readonly h: number;
}

export interface MemberBox extends Box {
  readonly id: string;               // member:<name>
  readonly name: string;
  readonly tone: Tone;
  readonly shape: Shape;
  readonly label: string;
  readonly unknown: boolean;
  readonly count: number;
  readonly cpu: number | null;
  readonly ram: number | null;
  /** The instances drawn in this column. */
  readonly nodes: readonly string[];
}

export interface GroupBox extends Box {
  readonly id: string;
  readonly label: string;
  /** null for the group of instances no stack owns. */
  readonly stack: string | null;
  readonly stackId: string | null;
  readonly ingress: boolean;
  readonly tone: Tone;
  readonly shape: Shape;
  readonly member: string;
  /** The instances drawn in this group. */
  readonly nodes: readonly string[];
  /** The applied revision is not the latest: there is something to plan. */
  readonly drift: boolean;
  /** Drawn on a member that is not the stack's (ADR 0008): an evacuation or a move. */
  readonly displaced: boolean;
}

export interface InstanceNode extends Box {
  readonly id: string;               // project/name
  readonly project: string;
  readonly name: string;
  readonly label: string;
  readonly meta: string;
  /** CT or VM. */
  readonly kind: string;
  readonly tone: Tone;
  readonly shape: Shape;
  readonly status: string;
  readonly unknown: boolean;
  readonly displaced: boolean;
  readonly networks: readonly string[];
  readonly member: string;
  readonly group: string;
  readonly stack: string | null;
  readonly service: string | null;
  /** A temporary copy of its stack, made to verify a backup (ADR 0020). */
  readonly copy: boolean;
  readonly cpu: number | null;
  readonly memory: number | null;
  readonly memoryUnlimited: boolean;
  readonly addresses: readonly string[];
}

export interface HostNode extends Box {
  readonly id: string;               // host:<name>
  readonly host: string;
  readonly label: string;
  readonly url: string;
  /** The instances it routes to, whose member it is drawn above. */
  readonly targets: readonly string[];
}

export type EdgeKind = 'route' | 'ref';

export interface Edge {
  readonly id: string;
  readonly from: string;
  readonly to: string;
  readonly kind: EdgeKind;
  /** A route whose member has no ingress: declared, but nothing serves it. */
  readonly missing: boolean;
  readonly d: string;
}

export interface NetworkEntry {
  readonly name: string;
  /** A managed network's type; null for a host interface a NIC takes as `parent`. */
  readonly type: string | null;
  readonly ipv4: string | null;
  readonly instances: readonly string[];
}

export interface MapLayout {
  readonly width: number;
  readonly height: number;
  readonly lane: Box | null;
  readonly members: readonly MemberBox[];
  readonly groups: readonly GroupBox[];
  readonly nodes: readonly InstanceNode[];
  readonly hosts: readonly HostNode[];
  readonly edges: readonly Edge[];
  readonly networks: readonly NetworkEntry[];
}

export function truncate(text: string, chars: number): string {
  return text.length > chars ? `${text.slice(0, chars - 1)}…` : text;
}

const byName = <T extends { name: string }>(a: T, b: T) => a.name.localeCompare(b.name);
const keyOf = (i: { project: string; name: string }) => `${i.project}/${i.name}`;
/** The stack it is drawn in: a temporary copy's is the one it copies. */
const drawnIn = (i: InventoryInstance) => i.copy_of?.id ?? i.stack;

export function layoutMap(input: MapInput): MapLayout {
  const { filter } = input;
  const stacksById = new Map(input.stacks.map((s) => [s.id, s]));
  const instances = input.instances
    .filter((i) => !filter.project || i.project === filter.project)
    .filter((i) => filter.unmanaged || i.managed)
    .filter((i) => !filter.member || i.member === filter.member);

  // Every member the cluster lists, and any an instance names that it does not.
  const statusOf = new Map(input.members.map((m) => [m.name, m.status]));
  for (const instance of input.instances) {
    if (instance.member && !statusOf.has(instance.member)) {
      statusOf.set(instance.member, 'unknown');
    }
  }
  const memberNames = [...statusOf.keys()]
    .filter((name) => !filter.member || name === filter.member)
    .sort((a, b) => a.localeCompare(b));

  // Which service each managed instance is, from the stacks' applied revisions.
  const serviceOf = new Map<string, { stack: Stack; service: string }>();
  for (const stack of input.stacks) {
    for (const service of stack.services ?? []) {
      for (const name of service.instances) {
        serviceOf.set(`${stack.project}/${name}`, { stack, service: service.name });
      }
    }
  }

  // Routes: the hosts each column's lane holds, by the member their service runs on.
  const shownStacks = input.stacks.filter((s) => !filter.project || s.project === filter.project);
  const routed: { host: string; url: string; stack: Stack; target: string; member: string }[] = [];
  for (const stack of shownStacks) {
    for (const service of stack.services ?? []) {
      for (const route of service.routes) {
        for (const name of service.instances) {
          const instance = instances.find((i) => i.project === stack.project && i.name === name);
          if (instance) {
            routed.push({ host: route.host, url: route.url, stack, target: keyOf(instance), member: instance.member });
          }
        }
      }
    }
  }
  const hostsByMember = new Map<string, { host: string; url: string }[]>();
  for (const r of routed) {
    const list = hostsByMember.get(r.member) ?? [];
    if (!list.some((h) => h.host === r.host)) {
      list.push({ host: r.host, url: r.url });
    }
    hostsByMember.set(r.member, list);
  }
  for (const list of hostsByMember.values()) {
    list.sort((a, b) => a.host.localeCompare(b.host));
  }
  const laneRows = Math.max(0, ...[...hostsByMember.values()].map((l) => l.length));
  const laneHeight = laneRows ? LANE_HEADER + laneRows * (HOST_HEIGHT + HOST_GAP) + LANE_BOTTOM : 0;
  const top = MARGIN + laneHeight;

  const members: MemberBox[] = [];
  const groups: GroupBox[] = [];
  const nodes: InstanceNode[] = [];
  const hosts: HostNode[] = [];
  const nodeById = new Map<string, InstanceNode>();
  const ingressOn = new Map<string, InstanceNode>();

  memberNames.forEach((memberName, column) => {
    const x = MARGIN + column * (COLUMN_WIDTH + COLUMN_GAP);
    const mine = instances.filter((i) => i.member === memberName);

    // The lane's hosts above this column.
    (hostsByMember.get(memberName) ?? []).forEach((h, row) => {
      hosts.push({
        id: `host:${h.host}`, host: h.host, label: truncate(h.host, HOST_CHARS), url: h.url,
        targets: routed.filter((r) => r.host === h.host && r.member === memberName && r.stack.role !== 'ingress').map((r) => r.target).sort(),
        x: x + GROUP_INSET, y: MARGIN + LANE_HEADER + row * (HOST_HEIGHT + HOST_GAP),
        w: COLUMN_WIDTH - 2 * GROUP_INSET, h: HOST_HEIGHT,
      });
    });

    // The groups of this column: each stack with an instance here or living here, then the rest.
    const stackIds = new Set(mine.map(drawnIn).filter((s): s is string => !!s));
    for (const stack of shownStacks) {
      if (stack.member === memberName) {
        stackIds.add(stack.id);
      }
    }
    const ordered = [...stackIds]
      .map((id) => stacksById.get(id) ?? null)
      .sort((a, b) => {
        if (!a || !b) {
          return a ? -1 : b ? 1 : 0;
        }
        return Number(b.role === 'ingress') - Number(a.role === 'ingress') || a.name.localeCompare(b.name);
      });
    // An instance whose stack corral does not list (deleted, or another corral's) is unmanaged here.
    const orphans = mine.filter((i) => !stacksById.has(drawnIn(i) ?? ''));
    const sections: { stack: Stack | null; members: InventoryInstance[] }[] = ordered
      .filter((s): s is Stack => s !== null)
      .map((stack) => ({
        stack,
        members: mine
          .filter((i) => drawnIn(i) === stack.id)
          .sort((a, b) => Number(!!a.copy_of) - Number(!!b.copy_of) || byName(a, b)),
      }));
    if (orphans.length) {
      sections.push({ stack: null, members: orphans.sort(byName) });
    }

    let y = top + MEMBER_HEADER;
    for (const section of sections) {
      const groupY = y;
      let nodeY = groupY + GROUP_HEADER;
      const groupId = section.stack ? `stack:${section.stack.id}:${memberName}` : `none:${memberName}`;
      for (const instance of section.members) {
        const id = keyOf(instance);
        const presentation = present('instance', instance.status);
        const displaced = !instance.copy_of && !!section.stack?.member && section.stack.member !== instance.member;
        const service = serviceOf.get(id)?.service ?? null;
        const usage = input.usage?.[id];
        const addresses = usage?.addresses ?? [];
        const meta = [
          instance.copy_of ? t().common.temporaryCopy : null,
          service && service !== instance.name ? service : null,
          addresses.find((a) => !a.includes(':')) ?? addresses[0] ?? null,
          addresses.length ? null : instance.networks?.join(', ') || null,
        ].filter(Boolean).join(' · ');
        const node: InstanceNode = {
          id, project: instance.project, name: instance.name,
          label: truncate(instance.name, NODE_CHARS), meta: truncate(meta, META_CHARS),
          kind: instance.type === 'virtual-machine' ? 'VM' : 'CT',
          tone: presentation.tone, shape: presentation.shape, status: presentation.label,
          unknown: presentation.tone === 'unknown', displaced,
          networks: instance.networks ?? [],
          member: memberName, group: groupId, stack: section.stack?.name ?? null, service, copy: !!instance.copy_of,
          cpu: usage?.cpu ?? null, memory: usage?.memory ?? null, memoryUnlimited: !!usage?.unlimited, addresses,
          x: x + 2 * GROUP_INSET, y: nodeY, w: COLUMN_WIDTH - 4 * GROUP_INSET, h: NODE_HEIGHT,
        };
        nodes.push(node);
        nodeById.set(id, node);
        if (section.stack?.role === 'ingress' && !ingressOn.has(memberName)) {
          ingressOn.set(memberName, node);
        }
        nodeY += NODE_HEIGHT + NODE_GAP;
      }
      const empty = section.members.length === 0;
      const height = GROUP_HEADER + (empty ? 20 : section.members.length * (NODE_HEIGHT + NODE_GAP) - NODE_GAP) + GROUP_INSET;
      const stack = section.stack;
      const stackLook = stack ? present('stack', stack.status) : null;
      groups.push({
        id: groupId,
        label: truncate(stack ? stack.name : t().map.noStack, GROUP_CHARS),
        stack: stack?.name ?? null,
        stackId: stack?.id ?? null,
        ingress: stack?.role === 'ingress',
        tone: stackLook?.tone ?? 'neutral',
        shape: stackLook?.shape ?? 'square',
        member: memberName,
        nodes: section.members.map(keyOf),
        drift: !!stack && stack.applied_revision != null && stack.applied_revision !== stack.latest_revision,
        displaced: !!stack?.member && stack.member !== memberName && !section.members.every((i) => !!i.copy_of),
        x: x + GROUP_INSET, y: groupY, w: COLUMN_WIDTH - 2 * GROUP_INSET, h: height,
      });
      y = groupY + height + GROUP_GAP;
    }

    const status = statusOf.get(memberName) ?? 'unknown';
    const presentation = present('member', status);
    const measured = input.members.find((m) => m.name === memberName);
    members.push({
      id: `member:${memberName}`, name: memberName,
      tone: presentation.tone, shape: presentation.shape, label: presentation.label,
      unknown: presentation.tone === 'unknown', count: mine.length,
      cpu: measured?.cpu ?? null, ram: measured?.ram ?? null, nodes: sections.flatMap((section) => section.members.map(keyOf)),
      x, y: top, w: COLUMN_WIDTH, h: y - top - GROUP_GAP + MEMBER_BOTTOM,
    });
  });

  // Every column as tall as the tallest, so the picture reads as one row of members.
  const tallest = Math.max(MEMBER_HEADER + MEMBER_BOTTOM, ...members.map((m) => m.h));
  const evened = members.map((m) => ({ ...m, h: tallest }));

  const edges: Edge[] = [];
  const hostById = new Map(hosts.map((h) => [h.id, h]));

  const seen = new Set<string>();
  const add = (from: Box & { id: string }, to: Box & { id: string }, kind: EdgeKind, missing = false) => {
    const id = `${kind}:${from.id}->${to.id}`;
    if (seen.has(id)) {
      return;
    }
    seen.add(id);
    edges.push({ id, from: from.id, to: to.id, kind, missing, d: path(from, to, from.id.startsWith('host:')) });
  };

  for (const r of routed) {
    const host = hostById.get(`host:${r.host}`);
    const target = nodeById.get(r.target);
    if (!host || !target || r.stack.role === 'ingress') {
      continue;
    }
    const ingress = ingressOn.get(r.member);
    if (ingress) {
      add(host, ingress, 'route');
      add(ingress, target, 'route');
    } else {
      add(host, target, 'route', true);
    }
  }

  for (const stack of shownStacks) {
    const services = new Map((stack.services ?? []).map((s) => [s.name, s]));
    for (const service of stack.services ?? []) {
      for (const ref of service.refs) {
        const target = services.get(ref);
        if (!target) {
          continue;
        }
        for (const fromName of service.instances) {
          for (const toName of target.instances) {
            const from = nodeById.get(`${stack.project}/${fromName}`);
            const to = nodeById.get(`${stack.project}/${toName}`);
            if (from && to) {
              add(from, to, 'ref');
            }
          }
        }
      }
    }
  }

  // Networks: the managed ones Incus lists, and any host interface a NIC takes as its parent.
  const managed = new Map((input.networks ?? []).map((n) => [n.name, n]));
  const joined = new Map<string, string[]>();
  for (const node of nodes) {
    for (const network of node.networks) {
      joined.set(network, [...(joined.get(network) ?? []), node.id]);
    }
  }
  const networkNames = new Set([...managed.keys(), ...joined.keys()]);
  const networks: NetworkEntry[] = [...networkNames].sort((a, b) => a.localeCompare(b)).map((name) => ({
    name,
    type: managed.get(name)?.type ?? null,
    ipv4: managed.get(name)?.ipv4 ?? null,
    instances: joined.get(name) ?? [],
  }));

  const width = Math.max(COLUMN_WIDTH + 2 * MARGIN, MARGIN * 2 + evened.length * (COLUMN_WIDTH + COLUMN_GAP) - COLUMN_GAP);
  return {
    width,
    height: top + tallest + MARGIN,
    lane: laneHeight ? { x: MARGIN / 2, y: MARGIN / 2, w: width - MARGIN, h: laneHeight - MARGIN } : null,
    members: evened,
    groups,
    nodes,
    hosts,
    edges,
    networks,
  };
}

/**
 * An edge between two boxes. A host drops down to the ingress below it; two nodes in one column
 * are joined by a curve out to the right, so it does not cross the nodes between them; nodes in
 * two columns, side to side.
 */
export function path(from: Box, to: Box, drop = false): string {
  const f = (n: number) => n.toFixed(1);
  const fromCx = from.x + from.w / 2;
  const toCx = to.x + to.w / 2;
  if (drop) {
    const sy = from.y + from.h;
    const ey = to.y;
    const mid = (sy + ey) / 2;
    return `M${f(fromCx)},${f(sy)} C${f(fromCx)},${f(mid)} ${f(toCx)},${f(mid)} ${f(toCx)},${f(ey)}`;
  }
  const sy = from.y + from.h / 2;
  const ey = to.y + to.h / 2;
  if (Math.abs(from.x - to.x) < 1) {
    const sx = from.x + from.w;
    const ex = to.x + to.w;
    const bulge = 18 + Math.min(26, Math.abs(ey - sy) / 8);
    return `M${f(sx)},${f(sy)} C${f(sx + bulge)},${f(sy)} ${f(ex + bulge)},${f(ey)} ${f(ex)},${f(ey)}`;
  }
  const rightward = from.x < to.x;
  const sx = rightward ? from.x + from.w : from.x;
  const ex = rightward ? to.x : to.x + to.w;
  const mid = (sx + ex) / 2;
  return `M${f(sx)},${f(sy)} C${f(mid)},${f(sy)} ${f(mid)},${f(ey)} ${f(ex)},${f(ey)}`;
}
