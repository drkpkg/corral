import { lastBackupOffers, lessThanAsked, otherLevels } from './last-backup';

describe('the last backup of a delete plan', () => {
  it('is less than asked when the plan takes it to a lower level than the manifest', () => {
    expect(lessThanAsked({ asked: 'readable', manifest: 'verified' })).toBe(true);
    expect(lessThanAsked({ asked: 'none', manifest: 'readable' })).toBe(true);
    expect(lessThanAsked({ asked: 'verified', manifest: 'verified' })).toBe(false);
    expect(lessThanAsked({ asked: 'none', manifest: 'none' })).toBe(false);
  });

  it('can be another one up to what the manifest asks, unless it is already made', () => {
    expect(otherLevels({ state: 'take', asked: 'verified', manifest: 'verified' })).toEqual(['readable', 'stored', 'none']);
    expect(otherLevels({ state: 'skipped', asked: 'none', manifest: 'readable' })).toEqual(['readable', 'stored']);
    expect(otherLevels({ state: 'reuse', asked: 'readable', manifest: 'verified' })).toEqual([]);
    expect(otherLevels({ state: 'none', asked: 'none', manifest: 'none' })).toEqual([]);
  });

  it('is offered lower only when the refusal is about it', () => {
    const refused = (last_backup?: unknown) => ({ status: 409, error: { title: 'Plan refused', problems: ['x'], last_backup } });
    expect(lastBackupOffers(refused({ asked: 'verified', manifest: 'verified', offers: ['none', 'stored'] }))).toEqual(['stored', 'none']);
    expect(lastBackupOffers(refused())).toEqual([]);
    expect(lastBackupOffers(new Error('x'))).toEqual([]);
  });
});
