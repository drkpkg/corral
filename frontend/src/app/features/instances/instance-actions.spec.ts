import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import { ToastService } from '../../shared/ui';
import { InstanceActions } from './instance-actions';

describe('an instance action', () => {
  let actions: InstanceActions;
  let reads: number;

  beforeEach(() => {
    TestBed.configureTestingModule({ providers: [InstanceActions] });
    actions = TestBed.inject(InstanceActions);
    reads = 0;
    actions.reread = async () => void (reads += 1);
  });

  it('puts a refusal in the error of whoever asked, and reads the instance again', async () => {
    const error = signal('');
    const ok = await actions.run('snapshot', error, async () => ({ outcome: 'failed', message: 'name in use' }), 'done');
    expect(ok).toBe(false);
    expect(error()).toBe('name in use');
    expect(reads).toBe(1);
    expect(actions.running()).toBe('');
    expect(TestBed.inject(ToastService).toasts()).toEqual([]);
  });

  it('says so and clears the last error when Incus took it', async () => {
    const error = signal('an older refusal');
    const ok = await actions.run('snapshot', error, async () => ({ outcome: 'succeeded', message: '' }), 'Snapshot made.');
    expect(ok).toBe(true);
    expect(error()).toBe('');
    expect(TestBed.inject(ToastService).toasts().map((toast) => toast.message)).toEqual(['Snapshot made.']);
  });

  it('is busy until the instance was read again', async () => {
    let release = () => {};
    actions.reread = () => new Promise<void>((resolve) => (release = resolve));
    const running = actions.run('restore', signal(''), async () => ({ outcome: 'succeeded', message: '' }), 'done');
    await Promise.resolve();
    await Promise.resolve();
    expect(actions.running()).toBe('restore');
    release();
    await running;
    expect(actions.running()).toBe('');
  });
});
