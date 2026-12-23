import { Backup } from '../../core/api-types';
import { BackupApi, BackupFeed, POLL_MS } from './backup-feed';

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

  it('reads no more once stopped', async () => {
    const backups = vi.fn().mockResolvedValue({ backups: [{ ...STORED, status: 'running' }] });
    const feed = new BackupFeed({ backups } as unknown as BackupApi, () => null);

    await feed.reload();
    feed.stop();
    await vi.advanceTimersByTimeAsync(POLL_MS * 3);

    expect(backups).toHaveBeenCalledTimes(1);
  });
});
