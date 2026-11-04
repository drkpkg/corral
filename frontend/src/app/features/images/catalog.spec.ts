import { RemoteImage } from '../../core/api-types';
import { NO_FILTER, distributions, filterCatalog, matches, offeredTypes, pullable } from './catalog';

function image(alias: string, os: string, variant = 'default', architecture = 'amd64', vm = true, container = true): RemoteImage {
  return {
    alias, aliases: [alias, alias.replace(/\d+(\.\d+)?/, 'codename')], os, release: null, release_title: null,
    variant, architecture, serial: '20261103_05:24', built_at: null,
    container_size: container ? 1 : null, vm_size: vm ? 2 : null, requirements: {}, local: [],
  };
}

const CATALOG = [
  image('debian/13', 'Debian'), image('debian/13/cloud', 'Debian', 'cloud'),
  image('debian/13', 'Debian', 'default', 'arm64'), image('alpine/3.22', 'Alpine'),
  image('ubuntu/24.04/desktop', 'Ubuntu', 'desktop', 'amd64', true, false),
];

describe('the remote catalog', () => {
  it('finds an image by every word of the search', () => {
    expect(matches(CATALOG[1], 'debian cloud')).toBe(true);
    expect(matches(CATALOG[1], 'DEBIAN 13')).toBe(true);
    expect(matches(CATALOG[0], 'debian cloud')).toBe(false);
    expect(matches(CATALOG[0], '  ')).toBe(true);
  });

  it('filters by distribution, variant, type and architecture together', () => {
    const containers = filterCatalog(CATALOG, { ...NO_FILTER, type: 'container', architecture: 'amd64' });
    expect(containers.map((i) => i.alias)).toEqual(['debian/13', 'debian/13/cloud', 'alpine/3.22']);
    expect(filterCatalog(CATALOG, { ...NO_FILTER, os: 'Debian', variant: 'cloud' }).length).toBe(1);
  });

  it('counts each distribution under the other filters, and not its own', () => {
    const f = { ...NO_FILTER, os: 'Debian', architecture: 'amd64' };
    expect(distributions(CATALOG, f)).toEqual([
      { os: 'Alpine', count: 1 }, { os: 'Debian', count: 2 }, { os: 'Ubuntu', count: 1 }]);
  });

  it('offers only the types the image has', () => {
    expect(offeredTypes(CATALOG[4])).toEqual(['vm']);
    expect(offeredTypes(CATALOG[0])).toEqual(['container', 'vm']);
  });

  it('pulls only for a member architecture, and lets Incus decide when they are unread', () => {
    expect(pullable(CATALOG[2], ['amd64'])).toBe(false);
    expect(pullable(CATALOG[0], ['amd64'])).toBe(true);
    expect(pullable(CATALOG[2], null)).toBe(true);
  });
});
