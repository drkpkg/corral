import { t } from '../core/i18n';
import { principal } from './principal';

describe('who did it', () => {
  it('names the schedule by the word the backend records for it, and a person as they came', () => {
    // backend/tests/domains/backups/test_clock.py holds the backend to the same word.
    expect(principal('schedule')).toBe(t().common.theSchedule);
    expect(principal('ana@HOME.EXAMPLE')).toBe('ana@HOME.EXAMPLE');
  });
});
