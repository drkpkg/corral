import { StackBackupState, StackSchedule } from '../../core/api-types';
import { t } from '../../core/i18n';

/** What a stack's row says of its scheduled backups. A fault wins over what is going on now. */
export function scheduleStatus(
  state: Pick<StackBackupState, 'attention' | 'running' | 'waiting'>,
): 'failed' | 'not-started' | 'unreadable' | 'running' | 'waiting' | 'scheduled' {
  if (state.attention) {
    return state.attention.kind;
  }
  if (state.running) {
    return 'running';
  }
  return state.waiting ? 'waiting' : 'scheduled';
}

/**
 * The run that is due and has not started, unless the stack's `attention` already says the same: a
 * run that is refused for ten minutes becomes `not-started` with the same reason.
 */
export function shownWaiting(state: Pick<StackBackupState, 'attention' | 'waiting'>): StackBackupState['waiting'] {
  const { attention, waiting } = state;
  const said = attention?.kind === 'not-started' && (!waiting?.reason || waiting.reason === attention.reason);
  return said ? null : waiting;
}

/** "7 diarias, 4 semanales". A key left out keeps none, so it is not listed. */
export function retentionLine(retention: StackSchedule['retention']): string {
  const words = t().backups.schedule;
  return (['daily', 'weekly', 'monthly'] as const)
    .filter((key) => retention[key])
    .map((key) => words[key](retention[key]!))
    .join(', ');
}

/** A command's arguments on one line, each one that a shell would split or read in quotes. */
export function commandLine(exec: readonly string[]): string {
  return exec.map((argument) => (/^[\w@%+=:,./-]+$/.test(argument) ? argument : JSON.stringify(argument))).join(' ');
}
