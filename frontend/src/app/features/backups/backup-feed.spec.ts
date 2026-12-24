import { Backup, StackCopy, StackSchedule } from '../../core/api-types';
import { BackupApi, BackupFeed, POLL_MS, changing } from './backup-feed';

const STORED = { id: 'b1', status: 'stored', operation: 7 } as Backup;

describe('the backup list', () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it('reads again while a backup is running, then stops and says so once', async () => {
    const backups = vi.fn()
      .mockResolvedValueOnce({ backups: [{ ...STORED, status: 'running' }] })
      .mockResolvedValue({ backups: [STORED] });
    const settled = vi.fn();
    const feed = new BackupFeed({ backups } as unknown as BackupApi, () => null, settled);

    await feed.reload();
    await vi.advanceTimersByTimeAsync(POLL_MS * 3);

    expect(backups).toHaveBeenCalledTimes(2);
    expect(settled).toHaveBeenCalledTimes(1);
  });

  it('follows a check until it ends, since the backup stays stored meanwhile', async () => {
    const api = {
      stackBackups: vi.fn()
        .mockResolvedValueOnce({ backups: [{ ...STORED, checking: true }] })
        .mockResolvedValue({ backups: [{ ...STORED, status: 'readable' }] }),
      checkStackBackup: vi.fn().mockResolvedValue({ ...STORED, checking: true }),
    };
    const feed = new BackupFeed(api as unknown as BackupApi, () => 'shop');

    await feed.check(STORED);
    expect(feed.view()?.backups[0].checking).toBe(true);
    await vi.advanceTimersByTimeAsync(POLL_MS * 3);

    expect(feed.view()?.backups[0].status).toBe('readable');
    expect(api.stackBackups).toHaveBeenCalledTimes(2);
  });

  it('follows a deletion and a scheduled run, but not what will not end by itself', () => {
    const deleting = { ...STORED, status: 'deleting', deletable: false } as Backup;
    const waiting = { due_at: '2026-12-24T07:00:00Z', reason: 'operation 12', refused: false, operation: 12 };
    const schedule = (more: Partial<StackSchedule>) => ({ backups: [STORED], schedule: { running: null, waiting: null, ...more } as StackSchedule });
    expect(changing({ backups: [deleting] })).toBe(true);
    expect(changing(schedule({ running: { due_at: waiting.due_at, operation: 9 } }))).toBe(true);
    expect(changing(schedule({ waiting }))).toBe(true);
    expect(changing({ backups: [{ ...STORED, verifying: true }] })).toBe(true);
    expect(changing({ backups: [STORED], copy: { status: 'removing' } as StackCopy })).toBe(true);
    expect(changing({ backups: [STORED], copy: { status: 'left' } as StackCopy })).toBe(false);
    // A deletion that failed stays `deleting`, and a refused run waits for a person.
    expect(changing({ backups: [{ ...deleting, deletable: true }] })).toBe(false);
    expect(changing(schedule({ waiting: { ...waiting, refused: true } }))).toBe(false);
  });

  it('reads a schedule again when its next run is due', async () => {
    vi.setSystemTime('2026-12-24T06:59:00Z');
    const view = (next_at: string) => ({
      backups: [STORED], schedule: { running: null, waiting: null, next_at, check: { next_at: null }, prune: { next_at: null } } as unknown as StackSchedule,
    });
    const stackBackups = vi.fn().mockResolvedValueOnce(view('2026-12-24T07:00:00Z')).mockResolvedValue(view('2026-12-25T07:00:00Z'));
    const feed = new BackupFeed({ stackBackups } as unknown as BackupApi, () => 'shop');

    await feed.reload();
    await vi.advanceTimersByTimeAsync(59_000);
    expect(stackBackups).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(1_000);
    expect(feed.view()?.schedule?.next_at).toBe('2026-12-25T07:00:00Z');
    feed.stop();
  });

  it('reads no more once stopped', async () => {
    const backups = vi.fn().mockResolvedValue({ backups: [{ ...STORED, status: 'running' }] });
    const feed = new BackupFeed({ backups } as unknown as BackupApi, () => null);

    await feed.reload();
    feed.stop();
    await vi.advanceTimersByTimeAsync(POLL_MS * 3);

    expect(backups).toHaveBeenCalledTimes(1);
  });
});
