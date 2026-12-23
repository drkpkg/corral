import { Draft } from './draft';

describe('a form draft', () => {
  it('follows the server while nothing was typed', () => {
    const draft = new Draft({ every: '', expiry: '' });
    draft.read({ every: '@daily', expiry: '7d' });
    expect(draft.value).toEqual({ every: '@daily', expiry: '7d' });
    expect(draft.dirty).toBe(false);
  });

  it('keeps what was typed through a read: a poll, another action, a refused save', () => {
    const draft = new Draft({ every: '', expiry: '' });
    draft.value.expiry = '14d';
    draft.read({ every: '@daily', expiry: '7d' });
    expect(draft.value).toEqual({ every: '', expiry: '14d' });
    expect(draft.dirty).toBe(true);
  });

  it('follows the server again after its own save', () => {
    const draft = new Draft({ every: '', expiry: '' });
    draft.value.expiry = '14d';
    draft.saved();
    expect(draft.dirty).toBe(false);
    draft.read({ every: '', expiry: '2w' });
    expect(draft.value.expiry).toBe('2w');
  });

  it('goes back to the last values read when the user discards', () => {
    const draft = new Draft({ every: '', expiry: '' });
    draft.value.expiry = '14d';
    draft.read({ every: '@daily', expiry: '7d' });
    draft.discard();
    expect(draft.value).toEqual({ every: '@daily', expiry: '7d' });
    expect(draft.dirty).toBe(false);
  });
});
