import { PathInfo } from '../../core/api-types';

/** Above this size a file is downloaded, not opened in the panel. */
export const VIEW_LIMIT = 1 << 20;
/** A directory with at most this many entries has its entries' kinds read when it opens. */
export const PROBE_LIMIT = 50;
/** Entries shown under a directory before "show more". */
export const SHOWN = 200;

/** `/etc/app/` + `config.ini`, and `..` one level up. */
export function joinPath(dir: string, entry: string): string {
  if (entry === '..') {
    const up = dir.replace(/\/[^/]*\/?$/, '');
    return up || '/';
  }
  return `${dir.replace(/\/$/, '')}/${entry}`;
}

/** `/etc/app/x` → `/`, `/etc`, `/etc/app`, `/etc/app/x`, each with its last segment's name. */
export function crumbs(path: string): { name: string; path: string }[] {
  const parts = path.split('/').filter(Boolean);
  return [{ name: '/', path: '/' }, ...parts.map((name, i) => ({ name, path: '/' + parts.slice(0, i + 1).join('/') }))];
}

/** Every directory from the root down to `path`'s parent (or `path` itself when it is one). */
export function ancestors(path: string): string[] {
  return crumbs(path).slice(0, -1).map((c) => c.path);
}

export interface TreeRow {
  readonly path: string;
  readonly name: string;
  readonly depth: number;
  /** What its stat said; null while nobody has looked (Incus lists names, not kinds). */
  readonly kind: PathInfo['type'] | null;
  readonly expanded: boolean;
  /** A "show more" row under a long directory: `path` is the directory. */
  readonly more?: number;
}

/**
 * The tree as rows, depth first, from the stats read so far. A directory shows its entries when it
 * is expanded and its stat is known; past `shown` of them, one row offers the rest.
 */
export function treeRows(
  stats: ReadonlyMap<string, PathInfo>,
  expanded: ReadonlySet<string>,
  shown: ReadonlyMap<string, number> = new Map(),
  root = '/',
): TreeRow[] {
  const rows: TreeRow[] = [];
  const walk = (dir: string, depth: number) => {
    const entries = stats.get(dir)?.entries ?? [];
    const limit = shown.get(dir) ?? SHOWN;
    for (const name of entries.slice(0, limit)) {
      const path = joinPath(dir, name);
      const kind = stats.get(path)?.type ?? null;
      const open = kind === 'directory' && expanded.has(path);
      rows.push({ path, name, depth, kind, expanded: open });
      if (open) {
        walk(path, depth + 1);
      }
    }
    if (entries.length > limit) {
      rows.push({ path: dir, name: '', depth, kind: null, expanded: false, more: entries.length - limit });
    }
  };
  if (expanded.has(root)) {
    walk(root, 0);
  }
  return rows;
}

/** A file's bytes as text, or null when they are not UTF-8 text (a NUL, or an invalid sequence). */
export function asText(bytes: ArrayBuffer): string | null {
  const view = new Uint8Array(bytes);
  if (view.includes(0)) {
    return null;
  }
  try {
    return new TextDecoder('utf-8', { fatal: true }).decode(view);
  } catch {
    return null;
  }
}

/** Incus's `X-Incus-Mode` as the four octal digits the upload takes ("644" → "0644"). */
export function fileMode(mode: string | null): string {
  const digits = (mode ?? '').replace(/^0o/, '');
  return /^[0-7]{1,4}$/.test(digits) ? digits.padStart(4, '0').slice(-4) : '0644';
}
