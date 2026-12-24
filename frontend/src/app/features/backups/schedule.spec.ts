import { BackupAttentionKind, StackBackupState } from '../../core/api-types';
import { setLang } from '../../core/i18n';
import { commandLine, retentionLine, scheduleStatus, shownAttention, shownWaiting } from './schedule';

const due = { due_at: '2026-12-24T07:00:00+00:00', operation: null };
const waiting = { ...due, reason: 'Recovery key not downloaded', refused: true };
const attention = (kind: BackupAttentionKind, reason: string): StackBackupState['attention'] =>
  ({ kind, reason, at: due.due_at, operation: null });

describe('the scheduled backups of a stack', () => {
  it('puts a fault before what is going on, and does not call a wait a fault', () => {
    const running = { due_at: due.due_at, operation: 9 };
    expect(scheduleStatus({ attention: attention('failed', 'x'), running, waiting: null })).toBe('failed');
    expect(scheduleStatus({ attention: null, running: null, waiting: { ...waiting, refused: false } })).toBe('waiting');
    expect(scheduleStatus({ attention: null, running: null, waiting: null })).toBe('scheduled');
  });

  it('gives a refusal once when it is also what needs attention', () => {
    expect(shownWaiting({ attention: attention('not-started', waiting.reason), waiting })).toBeNull();
    // An earlier fault says nothing of the run that waits now.
    expect(shownWaiting({ attention: attention('failed', waiting.reason), waiting })).toBe(waiting);
    expect(shownWaiting({ attention: attention('not-started', 'an older reason'), waiting })).toBe(waiting);
  });

  it('says once that a temporary copy was left behind', () => {
    const left = { attention: attention('copy-left', 'gb is offline') };
    expect(shownAttention(left, { status: 'left' })).toBeNull();
    expect(shownAttention(left, null)).toBe(left.attention);
    const unverified = { attention: attention('unverified', 'web did not answer') };
    expect(shownAttention(unverified, { status: 'left' })).toBe(unverified.attention);
  });

  it('lists only what the retention keeps', () => {
    setLang('es');
    expect(retentionLine({ daily: 7, monthly: 1 })).toBe('7 diarias, 1 mensual');
  });

  it('shows where each argument of a command ends', () => {
    expect(commandLine(['sh', '-c', 'pg_dump shop > /data/dump'])).toBe('sh -c "pg_dump shop > /data/dump"');
  });
});
