import { PlanAction } from '../../core/api-types';

export interface Loss {
  readonly kind: 'instance' | 'volume' | 'route';
  /** The instance, the volume or the route's host, as Incus names it. */
  readonly name: string;
}

const KINDS: Record<string, Loss['kind']> = {
  'delete-instance': 'instance',
  'delete-volume': 'volume',
  'remove-route': 'route',
};

/**
 * What applying a delete plan destroys, read from its actions: each instance with its root disk
 * and snapshots, each volume with its data, and each route. The plan's own lines say how; this
 * says what is gone afterwards, above the name the user types to confirm.
 */
export function losses(actions: readonly PlanAction[]): Loss[] {
  const found: Loss[] = [];
  for (const action of actions) {
    const kind = KINDS[action.action];
    if (kind) {
      found.push({ kind, name: kind === 'route' ? (action.params?.['host'] ?? action.target) : action.target });
    }
  }
  const order: Loss['kind'][] = ['instance', 'volume', 'route'];
  return found.sort((a, b) => order.indexOf(a.kind) - order.indexOf(b.kind));
}
