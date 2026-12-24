import { InventoryInstance, Stack } from '../../core/api-types';
import { setLang } from '../../core/i18n';
import { MapInput, layoutMap } from './map-layout';

const instance = (name: string, member: string, extra: Partial<InventoryInstance> = {}): InventoryInstance => ({
  project: 'default', name, member, type: 'container', status: 'Running', image: null, limits: {},
  stack: null, managed: false, networks: ['incusbr0'], copy_of: null, ...extra,
});

const stack = (name: string, member: string, extra: Partial<Stack> = {}): Stack => ({
  id: `id-${name}`, name, project: 'default', member, role: null, status: 'active',
  latest_revision: 1, applied_revision: 1, created_by: 'ana', created_at: '2026-10-13T00:00:00Z',
  ...extra,
});

const INGRESS = stack('ingress-node01', 'node01', {
  role: 'ingress', services: [{ name: 'caddy', instances: ['ingress-node01-caddy'], refs: [], routes: [] }],
});
const SHOP = stack('shop', 'node01', {
  latest_revision: 2,
  services: [
    { name: 'db', instances: ['shop-db'], refs: [], routes: [] },
    {
      name: 'web', instances: ['shop-web-a', 'shop-web-b'], refs: ['db', 'gone'],
      routes: [{ host: 'shop.home.example', service: 'web', port: 80, url: 'https://shop.home.example:9443' }],
    },
  ],
});

function input(extra: Partial<MapInput> = {}): MapInput {
  return {
    members: [{ name: 'node02', status: 'online' }, { name: 'node01', status: 'online' }],
    instances: [
      instance('jellyfin', 'node02', { networks: ['enp5s0'] }),
      instance('ingress-node01-caddy', 'node01', { stack: INGRESS.id, managed: true }),
      instance('shop-web-a', 'node01', { stack: SHOP.id, managed: true }),
      instance('shop-db', 'node02', { stack: SHOP.id, managed: true, status: 'Weird' }),
      instance('ghost', 'node03', { status: 'unknown' }),
    ],
    stacks: [SHOP, INGRESS],
    networks: [{ name: 'incusbr0', type: 'bridge', managed: true, ipv4: '10.42.0.1/24' }],
    filter: { project: null, member: null, unmanaged: true },
    ...extra,
  };
}

describe('the cluster map layout', () => {
  beforeEach(() => setLang('es'));

  it('is the same for the same input, whatever order the lists come in', () => {
    const shuffled = input();
    const reversed = { ...shuffled, instances: [...shuffled.instances].reverse(), stacks: [...shuffled.stacks].reverse() };
    expect(layoutMap(reversed)).toEqual(layoutMap(shuffled));
  });

  it('draws a column per member, by name, including one only an instance names', () => {
    expect(layoutMap(input()).members.map((m) => [m.name, m.label])).toEqual([
      ['node01', 'En línea'], ['node02', 'En línea'], ['node03', 'Sin datos'],
    ]);
  });

  it('puts the ingress first, the stacks by name, and the unmanaged last', () => {
    const groups = layoutMap(input()).groups.filter((g) => g.id.endsWith(':node01') || g.id.endsWith('node02'));
    expect(groups.map((g) => g.label)).toEqual(['ingress-node01', 'shop', 'shop', 'Sin stack']);
  });

  it('marks a stack drawn away from its member, and one with a revision to apply', () => {
    const groups = layoutMap(input()).groups;
    const away = groups.find((g) => g.id === `stack:${SHOP.id}:node02`)!;
    const home = groups.find((g) => g.id === `stack:${SHOP.id}:node01`)!;
    expect([away.displaced, home.displaced]).toEqual([true, false]);
    expect(home.drift).toBe(true);
    expect(layoutMap(input()).nodes.find((n) => n.name === 'shop-db')!.displaced).toBe(true);
  });

  it('draws a temporary copy last in the stack it copies, and not as displaced', () => {
    const copy = instance('a-copy', 'node02', { stack: 'c1', managed: true, copy_of: { id: SHOP.id, name: 'shop' } });
    const map = layoutMap(input({ instances: [...input().instances, copy] }));
    const group = map.groups.find((g) => g.id === `stack:${SHOP.id}:node02`)!;
    expect(group.nodes).toEqual(['default/shop-db', 'default/a-copy']);
    const node = map.nodes.find((n) => n.name === 'a-copy')!;
    expect([node.copy, node.stack, node.displaced]).toEqual([true, 'shop', false]);
    const alone = layoutMap(input({ instances: [copy] })).groups.find((g) => g.id === `stack:${SHOP.id}:node02`)!;
    expect(alone.displaced).toBe(false);
  });

  it('keeps an unknown status unknown, never stopped', () => {
    const ghost = layoutMap(input()).nodes.find((n) => n.name === 'ghost')!;
    expect([ghost.unknown, ghost.tone, ghost.status]).toEqual([true, 'unknown', 'Sin datos']);
  });

  it('routes a host through its member\'s ingress to every slot that exists', () => {
    const edges = layoutMap(input()).edges.filter((e) => e.kind === 'route');
    expect(edges.map((e) => [e.from, e.to, e.missing])).toEqual([
      ['host:shop.home.example', 'default/ingress-node01-caddy', false],
      ['default/ingress-node01-caddy', 'default/shop-web-a', false],
    ]);
  });

  it('draws a route with no ingress on its member as missing', () => {
    const noIngress = input({ instances: input().instances.filter((i) => i.name !== 'ingress-node01-caddy') });
    const edges = layoutMap(noIngress).edges.filter((e) => e.kind === 'route');
    expect(edges.map((e) => [e.from, e.to, e.missing])).toEqual([['host:shop.home.example', 'default/shop-web-a', true]]);
  });

  it('draws a reference only between instances that exist', () => {
    const refs = layoutMap(input()).edges.filter((e) => e.kind === 'ref');
    expect(refs.map((e) => [e.from, e.to])).toEqual([['default/shop-web-a', 'default/shop-db']]);
  });

  it('lists managed networks and the host interfaces NICs take', () => {
    expect(layoutMap(input()).networks.map((n) => [n.name, n.type, n.instances.length])).toEqual([
      ['enp5s0', null, 1], ['incusbr0', 'bridge', 4],
    ]);
  });

  it('gives each host the instances it routes to, and each box the instances drawn in it', () => {
    const map = layoutMap(input());
    expect(map.hosts.map((h) => [h.id, h.targets])).toEqual([['host:shop.home.example', ['default/shop-web-a']]]);
    expect(map.groups.find((g) => g.id === `stack:${SHOP.id}:node01`)!.nodes).toEqual(['default/shop-web-a']);
    expect(map.members.find((m) => m.name === 'node01')!.nodes).toEqual(['default/ingress-node01-caddy', 'default/shop-web-a']);
  });

  it('carries what the monitor read, and keeps a memory with no limit apart from one not read', () => {
    const map = layoutMap(input({
      usage: {
        'default/jellyfin': { cpu: 0.25, memory: null, unlimited: true, addresses: ['fd00::5', '10.42.0.60'] },
        'default/shop-web-a': { cpu: null, memory: 0.5, addresses: [] },
      },
    }));
    const jellyfin = map.nodes.find((n) => n.name === 'jellyfin')!;
    const web = map.nodes.find((n) => n.name === 'shop-web-a')!;
    expect([jellyfin.cpu, jellyfin.memory, jellyfin.memoryUnlimited, jellyfin.meta]).toEqual([0.25, null, true, '10.42.0.60']);
    expect([web.cpu, web.memory, web.memoryUnlimited, web.meta]).toEqual([null, 0.5, false, 'web · incusbr0']);
    expect(map.nodes.find((n) => n.name === 'ghost')!.cpu).toBeNull();
  });

  it('filters by member and hides the unmanaged', () => {
    const map = layoutMap(input({ filter: { project: null, member: 'node01', unmanaged: false } }));
    expect(map.members.map((m) => m.name)).toEqual(['node01']);
    expect(map.nodes.map((n) => n.name)).toEqual(['ingress-node01-caddy', 'shop-web-a']);
  });
});
