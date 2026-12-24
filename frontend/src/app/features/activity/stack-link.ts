import { ActivityEvent, Stack } from '../../core/api-types';

/**
 * The stack an event was about: a stack made again under the name of a deleted one is another, so
 * it is the last one of that name made before the event. null when `stacks` does not have it.
 */
export function stackOf(event: Pick<ActivityEvent, 'stack' | 'at'>, stacks: readonly Stack[]): Stack | null {
  const at = Date.parse(event.at);
  const [last] = stacks
    .filter((stack) => stack.name === event.stack && Date.parse(stack.created_at) <= at)
    .sort((a, b) => Date.parse(b.created_at) - Date.parse(a.created_at));
  return last ?? null;
}
