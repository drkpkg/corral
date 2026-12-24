import { IncusWarning, LeftCopy, Stack, WarningsView } from '../../core/api-types';
import { NodeRow } from '../../core/cluster.store';
import { firstLine } from '../../shared/format';

/**
 * How bad, worst first. `unknown` is corral not knowing, which ranks above a warning: it may be
 * hiding a failure (CLAUDE.md, "Unknown is not zero"). `seen` is an Incus warning an operator
 * marked as seen; it stays listed, last, until Incus resolves it.
 */
export type AttentionLevel = 'critical' | 'unknown' | 'warning' | 'low' | 'seen';
/** `warnings` is the list of Incus warnings itself, when it could not be read. */
export type AttentionKind = 'node' | 'stack' | 'backup' | 'warnings' | 'warning';

export interface AttentionItem {
  readonly id: string;
  readonly level: AttentionLevel;
  readonly kind: AttentionKind;
  /** The node, the stack or the warning's type. */
  readonly name: string;
  /** The node's or the stack's status, or what is wrong with the stack's backups, for its pill. */
  readonly status: string;
  /** Text from Incus or the backend, shown as sent; '' when there is none. */
  readonly detail: string;
  /** Where to look at it. null: the row says it all, or has its own actions. */
  readonly link: readonly string[] | null;
  readonly warning: IncusWarning | null;
}

const LEVELS: AttentionLevel[] = ['critical', 'unknown', 'warning', 'low', 'seen'];
const KINDS: AttentionKind[] = ['node', 'stack', 'backup', 'warnings', 'warning'];
const NODE: Record<string, AttentionLevel> = { offline: 'critical', unknown: 'unknown', degraded: 'warning' };
/** A stack's status follows its last operation: `failed`, or `unknown` when it was not confirmed. */
const STACK: Record<string, AttentionLevel> = { failed: 'critical', unknown: 'unknown' };
const WARNING: Record<string, AttentionLevel> = { high: 'critical', moderate: 'warning', low: 'low' };

/**
 * What needs someone to look, ordered by severity (docs/design.md, "Dashboard"): nodes that are
 * offline, unread or degraded, stacks whose last operation failed or was not confirmed, stacks
 * whose scheduled backups failed, did not start or could not be confirmed, temporary copies that
 * were not deleted, and Incus's own warnings.
 */
export function attention(
  nodes: readonly NodeRow[],
  stacks: readonly Stack[],
  warnings: WarningsView | null,
  copiesLeft: readonly LeftCopy[] = [],
): AttentionItem[] {
  const items: AttentionItem[] = [];
  for (const node of nodes) {
    const level = NODE[node.status];
    if (level) {
      items.push({
        id: `node/${node.name}`, level, kind: 'node', name: node.name, status: node.status,
        detail: node.live?.reason || node.message || '', link: ['/nodes', node.name], warning: null,
      });
    }
  }
  for (const stack of stacks) {
    const level = STACK[stack.status];
    if (level) {
      items.push({ id: `stack/${stack.id}`, level, kind: 'stack', name: stack.name, status: stack.status, detail: '', link: ['/stacks', stack.name], warning: null });
    }
    const backup = stack.backups?.attention;
    if (backup) {
      items.push({
        id: `backup/${stack.id}`, level: backup.kind === 'copy-left' ? 'warning' : 'critical', kind: 'backup', name: stack.name, status: backup.kind,
        detail: firstLine(backup.reason), link: ['/stacks', stack.name], warning: null,
      });
    }
  }
  for (const copy of copiesLeft) {
    items.push({
      id: `copy/${copy.id}`, level: 'warning', kind: 'backup', name: copy.stack, status: 'copy-left', detail: firstLine(copy.error ?? ''),
      // A stack that was deleted has no page.
      link: !copy.stack_deleted ? ['/stacks', copy.stack] : copy.operation !== null ? ['/operations', `${copy.operation}`] : null, warning: null,
    });
  }
  if (warnings?.status === 'unknown') {
    items.push({ id: 'warnings', level: 'unknown', kind: 'warnings', name: '', status: 'unknown', detail: warnings.reason ?? '', link: null, warning: null });
  }
  for (const warning of warnings?.warnings ?? []) {
    items.push({
      id: `warning/${warning.uuid}`,
      level: warning.status === 'acknowledged' ? 'seen' : (WARNING[warning.severity] ?? 'low'),
      kind: 'warning', name: warning.type, status: warning.severity, detail: warning.message, link: null, warning,
    });
  }
  return items.sort(
    (a, b) =>
      LEVELS.indexOf(a.level) - LEVELS.indexOf(b.level) ||
      KINDS.indexOf(a.kind) - KINDS.indexOf(b.kind) ||
      a.name.localeCompare(b.name),
  );
}
