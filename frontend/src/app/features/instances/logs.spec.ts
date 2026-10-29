import { atEnd, mergeLog } from './logs';

describe('mergeLog', () => {
  it('takes the first read, and a read that extends what is shown', () => {
    expect(mergeLog('', 'a\n')).toBe('a\n');
    expect(mergeLog('a\n', 'a\nb\n')).toBe('a\nb\n');
    expect(mergeLog('a\n', 'a\n')).toBe('a\n');
  });

  it('keeps the older text when the 64 KiB window slid past it', () => {
    const shown = 'old\n' + 'x'.repeat(3000) + '\nend\n';
    const read = shown.slice(10) + 'new\n';
    expect(mergeLog(shown, read)).toBe(shown + 'new\n');
  });

  it('replaces the text when the read does not continue it (a restart)', () => {
    expect(mergeLog('booted\nrunning\n', 'booted again\n')).toBe('booted again\n');
  });

  it('drops whole lines from the top past the cap', () => {
    expect(mergeLog('', 'aaaa\nbbbb\ncccc\n', 8)).toBe('cccc\n');
  });
});

describe('atEnd', () => {
  it('is following at the bottom and within a line of it, not further up', () => {
    expect(atEnd({ scrollTop: 600, scrollHeight: 1000, clientHeight: 400 })).toBe(true);
    expect(atEnd({ scrollTop: 590, scrollHeight: 1000, clientHeight: 400 })).toBe(true);
    expect(atEnd({ scrollTop: 300, scrollHeight: 1000, clientHeight: 400 })).toBe(false);
  });
});
