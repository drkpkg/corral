import { LastBackup, LastBackupLevel, LastBackupRefusal } from '../../core/api-types';

/** Highest first. */
const LEVELS: readonly LastBackupLevel[] = ['verified', 'readable', 'stored', 'none'];

const below = (level: LastBackupLevel, other: LastBackupLevel) => LEVELS.indexOf(level) > LEVELS.indexOf(other);

/** The plan takes less than the manifest asks for, which has to be said where it is confirmed. */
export function lessThanAsked(last: Pick<LastBackup, 'asked' | 'manifest'>): boolean {
  return below(last.asked, last.manifest);
}

/** The other last backups this plan could have had, up to the one the manifest asks for. */
export function otherLevels(last: Pick<LastBackup, 'state' | 'asked' | 'manifest'>): LastBackupLevel[] {
  if (last.state === 'reuse' || last.manifest === 'none') {
    return [];
  }
  return LEVELS.filter((level) => level !== last.asked && !below(last.manifest, level));
}

/** Read from the refusal's `last_backup` and never from its sentences, which are the API's to word. */
export function lastBackupOffers(error: unknown): LastBackupLevel[] {
  const refusal = (error as { error?: { last_backup?: Partial<LastBackupRefusal> | null } } | null)?.error?.last_backup;
  const offers = refusal?.offers;
  return Array.isArray(offers) ? LEVELS.filter((level) => offers.includes(level)) : [];
}
