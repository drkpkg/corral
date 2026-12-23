import {
  Backup,
  RestoreOptions,
  RestoreRequest,
  RestoreSpool,
  RestoreTarget,
  RestoreTargetVolume,
} from '../../core/api-types';
import { parseSize } from '../../core/cluster.store';
import { complete as onTarget } from './backup-rows';

/**
 * A backup that is whole on its target gets "Restaurar…". Whether it can be restored, and why
 * not, is for the form to say: the list does not carry the reason.
 */
export function offered(backup: Pick<Backup, 'status'>): boolean {
  return onTarget(backup);
}

/**
 * The form is not shown. `restorable` is about the backup alone, and `refusal` also covers what
 * is not the backup's, such as a missing recovery key, so either one is enough.
 */
export function refused(options: Pick<RestoreOptions, 'refusal'> & { backup: Pick<Backup, 'restorable'> }): boolean {
  return options.refusal !== null || !options.backup.restorable;
}

/** A volume of the backup: its name and the size it was declared with. */
export interface SourceVolume {
  name: string;
  size: string;
}

/** Each volume of the backup to a volume of the target stack; '' while its row is not set. */
export type VolumeMap = Readonly<Record<string, string>>;

/** `gone`: the target has no such volume. `small`: it is smaller. `shared`: another row has it. */
export type RowFault = 'unset' | 'gone' | 'small' | 'shared';

/** The backup's own stack first, then by name. */
export function orderTargets(targets: readonly RestoreTarget[]): RestoreTarget[] {
  return [...targets].sort((a, b) => Number(b.same) - Number(a.same) || a.stack.localeCompare(b.stack));
}

export function emptyMap(sources: readonly SourceVolume[]): VolumeMap {
  return Object.fromEntries(sources.map((source) => [source.name, '']));
}

/** True only when both sizes are read and the target's is smaller: an unread size is not small. */
export function tooSmall(source: SourceVolume, target: RestoreTargetVolume): boolean {
  const needed = parseSize(source.size);
  const offered = parseSize(target.size);
  return needed !== null && offered !== null && offered < needed;
}

/**
 * The map with every unset row filled by the target's volume of the same name, when it is large
 * enough and no row has it. Rows already set are left alone.
 */
export function fillByName(
  sources: readonly SourceVolume[],
  volumes: readonly RestoreTargetVolume[],
  map: VolumeMap,
): VolumeMap {
  const next: Record<string, string> = { ...map };
  const taken = new Set(Object.values(map).filter(Boolean));
  for (const source of sources) {
    const match = volumes.find((volume) => volume.name === source.name);
    if (next[source.name] || !match || taken.has(match.name) || tooSmall(source, match)) {
      continue;
    }
    next[source.name] = match.name;
    taken.add(match.name);
  }
  return next;
}

/** What is wrong with each row, or null. The server checks the same and has the last word. */
export function faults(
  sources: readonly SourceVolume[],
  volumes: readonly RestoreTargetVolume[],
  map: VolumeMap,
): Record<string, RowFault | null> {
  const uses = new Map<string, number>();
  for (const source of sources) {
    const chosen = map[source.name];
    if (chosen) {
      uses.set(chosen, (uses.get(chosen) ?? 0) + 1);
    }
  }
  return Object.fromEntries(sources.map((source) => [source.name, fault(source, volumes, map, uses)]));
}

function fault(
  source: SourceVolume,
  volumes: readonly RestoreTargetVolume[],
  map: VolumeMap,
  uses: ReadonlyMap<string, number>,
): RowFault | null {
  const chosen = map[source.name];
  if (!chosen) {
    return 'unset';
  }
  const volume = volumes.find((candidate) => candidate.name === chosen);
  if (!volume) {
    return 'gone';
  }
  if (tooSmall(source, volume)) {
    return 'small';
  }
  return uses.get(chosen)! > 1 ? 'shared' : null;
}

/** The target declares fewer volumes than the backup holds, so no map of it can be complete. */
export function tooFew(sources: readonly SourceVolume[], volumes: readonly RestoreTargetVolume[]): boolean {
  return volumes.length < sources.length;
}

/** Every volume of the backup goes to a different volume that can hold it. */
export function complete(
  sources: readonly SourceVolume[],
  volumes: readonly RestoreTargetVolume[],
  map: VolumeMap,
): boolean {
  return sources.length > 0 && Object.values(faults(sources, volumes, map)).every((found) => found === null);
}

/**
 * What a refused plan read of where Incus spools the archives, when the space there is what it
 * could not read. It is the one refusal a request may go past, by saying so. Read from the
 * refusal's `spool` and never from its sentences, which are the API's to word.
 */
export function unknownSpool(error: unknown): RestoreSpool | null {
  const spool = (error as { error?: { spool?: Partial<RestoreSpool> | null } } | null)?.error?.spool;
  if (!spool || typeof spool.member !== 'string' || typeof spool.needed !== 'number') {
    return null;
  }
  if (spool.needed <= 0 || (spool.free ?? null) !== null) {
    return null;
  }
  return { member: spool.member, volume: spool.volume ?? null, needed: spool.needed, free: null, accepted: false };
}

export function restoreRequest(
  backup: string,
  sources: readonly SourceVolume[],
  map: VolumeMap,
  acceptUnknownSpool = false,
): RestoreRequest {
  const volumes = Object.fromEntries(sources.map((source) => [source.name, map[source.name]]));
  return acceptUnknownSpool ? { backup, volumes, accept_unknown_spool: true } : { backup, volumes };
}
