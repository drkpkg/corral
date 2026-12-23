import { t } from '../core/i18n';

/** What the backend records as the author of what its clock starts (ADR 0020). */
const SCHEDULE = 'schedule';

/** Who did it, for a sentence or a cell. A person's name shows as it came. */
export function principal(name: string): string {
  return name === SCHEDULE ? t().common.theSchedule : name;
}
