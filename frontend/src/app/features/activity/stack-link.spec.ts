import { Stack } from '../../core/api-types';
import { stackOf } from './stack-link';

const stack = (id: string, status: string, day: number) =>
  ({ id, name: 'shop', status, created_at: `2026-12-${day}T03:00:00+00:00` }) as Stack;

describe('the stack of an activity event', () => {
  const stacks = [stack('new', 'active', 15), stack('old', 'deleted', 10)];

  it('is the one that had the name then', () => {
    expect(stackOf({ stack: 'shop', at: '2026-12-12T00:00:00+00:00' }, stacks)?.id).toBe('old');
    expect(stackOf({ stack: 'shop', at: '2026-12-16T00:00:00+00:00' }, stacks)?.id).toBe('new');
  });

  it('is not known when the list does not have it', () => {
    expect(stackOf({ stack: 'blog', at: '2026-12-16T00:00:00+00:00' }, stacks)).toBeNull();
  });
});
