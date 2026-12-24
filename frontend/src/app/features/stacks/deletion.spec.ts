import { deletionNotice } from './deletion';

describe("what a stack's page says of its deletion", () => {
  it('says the last backup is being made until something is deleted', () => {
    expect(deletionNotice({ status: 'running', destroying: false, asked: 'verified' })).toBe('backing-up');
    expect(deletionNotice({ status: 'running', destroying: true, asked: 'verified' })).toBe('destroying');
    expect(deletionNotice({ status: 'running', destroying: false, asked: 'none' })).toBe('destroying');
  });

  it('says nothing was deleted only when that is so', () => {
    expect(deletionNotice({ status: 'failed', destroying: false, asked: 'readable' })).toBe('stopped');
    expect(deletionNotice({ status: 'unknown', destroying: true, asked: 'readable' })).toBe('partial');
    expect(deletionNotice({ status: 'completed', destroying: true, asked: 'readable' })).toBeNull();
    expect(deletionNotice(null)).toBeNull();
  });
});
