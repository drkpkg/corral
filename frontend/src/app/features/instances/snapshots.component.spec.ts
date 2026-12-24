import { ComponentFixture, TestBed } from '@angular/core/testing';

import { InstanceDetail } from '../../core/api-types';
import { ApiService } from '../../core/api.service';
import { AuthService } from '../../core/auth.service';
import { InstanceActions } from './instance-actions';
import { InstanceSnapshotsComponent } from './snapshots.component';

function detail(over: Partial<InstanceDetail> = {}): InstanceDetail {
  return {
    project: 'default', name: 'web', type: 'container', status: 'Running', member: 'gb', description: '',
    created_at: '2026-12-01T12:00:00Z', managed: false, stack: null, image: null, config: {}, environment_keys: [],
    devices: {}, own_devices: [], profiles: [], state: {} as InstanceDetail['state'], snapshots: [], backups: [],
    warnings: [], displays: [], copy_of: null, ...over,
  };
}

describe('the snapshots tab', () => {
  const api = { snapshotCreate: vi.fn(), snapshotDelete: vi.fn(), instanceConfig: vi.fn() };
  let fixture: ComponentFixture<InstanceSnapshotsComponent>;
  let page: HTMLElement;

  beforeEach(async () => {
    vi.clearAllMocks();
    // jsdom has no modal dialogs.
    HTMLDialogElement.prototype.showModal = function (this: HTMLDialogElement) {
      this.setAttribute('open', '');
    };
    HTMLDialogElement.prototype.close = function (this: HTMLDialogElement) {
      this.removeAttribute('open');
      this.dispatchEvent(new Event('close'));
    };
    TestBed.configureTestingModule({
      providers: [InstanceActions, { provide: ApiService, useValue: api }, { provide: AuthService, useValue: { can: () => true } }],
    });
    fixture = TestBed.createComponent(InstanceSnapshotsComponent);
    page = fixture.nativeElement;
    await show(detail());
  });

  async function show(next: InstanceDetail): Promise<void> {
    fixture.componentRef.setInput('detail', next);
    fixture.componentRef.setInput('editable', true);
    await settle();
  }

  async function settle(): Promise<void> {
    await new Promise((resolve) => setTimeout(resolve));
    await fixture.whenStable();
  }

  function field(id: string): HTMLInputElement {
    return page.querySelector(`#${id}`) as HTMLInputElement;
  }

  async function type(id: string, value: string): Promise<void> {
    field(id).value = value;
    field(id).dispatchEvent(new Event('input'));
    await settle();
  }

  it('keeps the name typed when Incus refuses the snapshot, and clears it once it is made', async () => {
    api.snapshotCreate.mockResolvedValueOnce({ outcome: 'failed', message: 'Snapshot name in use' });
    await type('snapshot-name', 'before-upgrade');
    (field('snapshot-name').form!.querySelector('button[type=submit]') as HTMLButtonElement).click();
    await settle();
    expect(api.snapshotCreate).toHaveBeenCalledWith('default', 'web', 'before-upgrade');
    expect(field('snapshot-name').value).toBe('before-upgrade');
    expect(page.querySelector('[role=alert]')?.textContent).toContain('Snapshot name in use');

    api.snapshotCreate.mockResolvedValueOnce({ outcome: 'succeeded', message: '' });
    (field('snapshot-name').form!.querySelector('button[type=submit]') as HTMLButtonElement).click();
    await settle();
    expect(field('snapshot-name').value).toBe('');
    expect(page.querySelector('[role=alert]')).toBeNull();
  });

  it('follows the instance while the schedule is untouched, and keeps an edit through a new read', async () => {
    await show(detail({ config: { 'snapshots.expiry': '7d' } }));
    expect(field('schedule-expiry').value).toBe('7d');

    await type('schedule-expiry', '14d');
    await show(detail({ status: 'Stopped', config: { 'snapshots.expiry': '7d' } }));
    expect(field('schedule-expiry').value).toBe('14d');
  });

  it('asks before it deletes a snapshot', async () => {
    api.snapshotDelete.mockResolvedValue({ outcome: 'succeeded', message: '' });
    await show(detail({ snapshots: [{ name: 'nightly', created_at: '2026-12-01T03:00:00Z', expires_at: null, stateful: false }] }));
    const buttons = page.querySelectorAll('li button');
    (buttons[buttons.length - 1] as HTMLButtonElement).click();
    await settle();
    expect(api.snapshotDelete).not.toHaveBeenCalled();
    const confirm = page.querySelector('dialog[open] button[corralButton=danger]') as HTMLButtonElement;
    expect(confirm).not.toBeNull();

    confirm.click();
    await settle();
    expect(api.snapshotDelete).toHaveBeenCalledWith('default', 'web', 'nightly');
    expect(page.querySelector('dialog[open]')).toBeNull();
  });

  it('shows a refused delete inside its dialog, which stays open', async () => {
    api.snapshotDelete.mockResolvedValue({ outcome: 'failed', message: 'Snapshot has dependent copies' });
    await show(detail({ snapshots: [{ name: 'nightly', created_at: '2026-12-01T03:00:00Z', expires_at: null, stateful: false }] }));
    const buttons = page.querySelectorAll('li button');
    (buttons[buttons.length - 1] as HTMLButtonElement).click();
    await settle();
    (page.querySelector('dialog[open] button[corralButton=danger]') as HTMLButtonElement).click();
    await settle();
    expect(page.querySelector('dialog[open] [role=alert]')?.textContent).toContain('Snapshot has dependent copies');
    expect(page.querySelectorAll('[role=alert]').length).toBe(1);
  });
});
