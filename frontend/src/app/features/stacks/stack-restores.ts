import {
  RestoreVolume,
  RestoreVolumeKind,
  StackRestore,
  StackRestores,
} from '../../core/api-types';

/**
 * One line of a restore's volumes. `gone`: Incus answered and has neither the volume it replaced
 * nor an imported one. `unknown`: Incus did not answer, so nothing is said to be gone.
 */
export interface VolumeRow {
  role: string;
  kind: RestoreVolumeKind | null;
  volume: RestoreVolume | null;
  state: 'present' | 'gone' | 'unknown';
}

export function volumeRows(restore: StackRestore, incus: StackRestores['incus']): VolumeRow[] {
  return restore.volumes.flatMap((entry) => {
    const rows: VolumeRow[] = [];
    if (entry.kept) {
      rows.push({ role: entry.role, kind: 'kept', volume: entry.kept, state: 'present' });
    }
    if (entry.incoming) {
      rows.push({ role: entry.role, kind: 'left', volume: entry.incoming, state: 'present' });
    }
    return rows.length ? rows : [{ role: entry.role, kind: null, volume: null, state: incus === 'ok' ? 'gone' : 'unknown' }];
  });
}

/** A restore and its volumes. `restore` is null for volumes that carry a restore's keys and have no record. */
export interface RestoreEntry {
  id: string;
  restore: StackRestore | null;
  rows: VolumeRow[];
}

/** The recorded restores, newest first as they came, then the volumes without a record by restore. */
export function restoreEntries(view: StackRestores): RestoreEntry[] {
  const loose = new Map<string, VolumeRow[]>();
  for (const volume of view.unrecorded) {
    const rows = loose.get(volume.restore) ?? [];
    rows.push({ role: volume.role, kind: volume.kind, volume, state: 'present' });
    loose.set(volume.restore, rows);
  }
  return [
    ...view.restores.map((restore) => ({ id: restore.id, restore, rows: volumeRows(restore, view.incus) })),
    ...[...loose].map(([id, rows]) => ({ id, restore: null, rows })),
  ];
}

/** Something is shown: a restore, a volume without one, or that Incus could not be read. */
export function hasContent(view: StackRestores | null): boolean {
  return !!view && (view.restores.length > 0 || view.unrecorded.length > 0 || view.incus === 'unknown');
}

export function running(view: StackRestores): boolean {
  return view.restores.some((restore) => restore.status === 'running');
}
