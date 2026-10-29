import { PathInfo } from '../../core/api-types';
import { ancestors, asText, crumbs, fileMode, joinPath, treeRows } from './files';

describe('joinPath', () => {
  it('goes down and up', () => {
    expect(joinPath('/', 'etc')).toBe('/etc');
    expect(joinPath('/etc/app', 'config.ini')).toBe('/etc/app/config.ini');
    expect(joinPath('/etc/app', '..')).toBe('/etc');
    expect(joinPath('/etc', '..')).toBe('/');
    expect(joinPath('/', '..')).toBe('/');
  });
});

describe('crumbs and ancestors', () => {
  it('walks from the root down', () => {
    expect(crumbs('/etc/app/x.ini').map((c) => c.path)).toEqual(['/', '/etc', '/etc/app', '/etc/app/x.ini']);
    expect(crumbs('/')).toEqual([{ name: '/', path: '/' }]);
    expect(ancestors('/etc/app/x.ini')).toEqual(['/', '/etc', '/etc/app']);
  });
});

describe('treeRows', () => {
  const dir = (entries: string[]): PathInfo => ({ path: '', type: 'directory' as const, mode: null, uid: null, gid: null, modified: null, size: null, entries });
  const file: PathInfo = { path: '', type: 'file' as const, mode: null, uid: null, gid: null, modified: null, size: 1 };

  it('shows an expanded directory\'s entries, unknown kinds as unknown, and nothing under a closed one', () => {
    const stats = new Map<string, PathInfo>([['/', dir(['etc', 'hosts', 'srv'])], ['/etc', dir(['app'])], ['/hosts', file], ['/srv', dir(['x'])]]);
    const rows = treeRows(stats, new Set(['/', '/etc']));
    expect(rows.map((r) => [r.path, r.depth, r.kind, r.expanded])).toEqual([
      ['/etc', 0, 'directory', true],
      ['/etc/app', 1, null, false],
      ['/hosts', 0, 'file', false],
      ['/srv', 0, 'directory', false],
    ]);
  });

  it('offers the rest of a long directory in one row', () => {
    const stats = new Map<string, PathInfo>([['/', dir(['a', 'b', 'c'])]]);
    const rows = treeRows(stats, new Set(['/']), new Map([['/', 2]]));
    expect(rows.map((r) => r.path)).toEqual(['/a', '/b', '/']);
    expect(rows[2].more).toBe(1);
  });
});

describe('asText and fileMode', () => {
  it('reads UTF-8 text and refuses bytes that are not', () => {
    expect(asText(new TextEncoder().encode('año\n').buffer as ArrayBuffer)).toBe('año\n');
    expect(asText(new Uint8Array([0x61, 0, 0x62]).buffer)).toBeNull();
    expect(asText(new Uint8Array([0xff, 0xfe, 0x41]).buffer)).toBeNull();
  });

  it('gives four octal digits', () => {
    expect(fileMode('644')).toBe('0644');
    expect(fileMode('0755')).toBe('0755');
    expect(fileMode(null)).toBe('0644');
  });
});
