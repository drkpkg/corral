import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { Backup } from '../../core/api-types';
import { ApiService } from '../../core/api.service';
import { AuthService } from '../../core/auth.service';
import { BackupListComponent } from './backup-list.component';

const BACKUP = {
  id: 'b1', stack: 'shop', target: 'nas', status: 'stored', deletable: true, stack_deleted: true, scheduled_for: null,
  error: null, check_error: null, created_by: 'ana', created_at: '2026-12-10T03:00:00+00:00', operation: 7,
} as unknown as Backup;

describe('deleting a backup from its list', () => {
  const api = { backups: vi.fn(), deleteStackBackup: vi.fn() };
  let role: string;
  let fixture: ComponentFixture<BackupListComponent>;
  let page: HTMLElement;

  async function settle(): Promise<void> {
    await new Promise((resolve) => setTimeout(resolve));
    await fixture.whenStable();
  }

  async function open(as: string): Promise<void> {
    role = as;
    vi.resetAllMocks();
    // jsdom has no modal dialogs.
    HTMLDialogElement.prototype.showModal = function (this: HTMLDialogElement) {
      this.setAttribute('open', '');
    };
    HTMLDialogElement.prototype.close = function (this: HTMLDialogElement) {
      this.removeAttribute('open');
      this.dispatchEvent(new Event('close'));
    };
    api.backups.mockResolvedValue({ backups: [BACKUP], time_zone: 'UTC' });
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]), { provide: ApiService, useValue: api },
        { provide: AuthService, useValue: { can: (needed: string) => needed === 'operator' || role === 'admin' } },
      ],
    });
    fixture = TestBed.createComponent(BackupListComponent);
    fixture.componentRef.setInput('heading', 'Backups');
    page = fixture.nativeElement;
    await settle();
  }

  const rowButtons = () => [...page.querySelectorAll('tbody button')] as HTMLButtonElement[];
  const submit = () => page.querySelector('dialog form')!.dispatchEvent(new Event('submit'));

  async function type(value: string): Promise<void> {
    const input = page.querySelector('#delete-backup') as HTMLInputElement;
    input.value = value;
    input.dispatchEvent(new Event('input'));
    await settle();
  }

  it('offers it to an admin only, and does not link to a stack that is gone', async () => {
    await open('operator');
    expect(rowButtons().length).toBe(1);
    expect(page.querySelector('a[href="/stacks/shop"]')).toBeNull();
    TestBed.resetTestingModule();
    await open('admin');
    expect(rowButtons().length).toBe(2);
  });

  it('sends it once the stack name is typed, and keeps a refusal inside the dialog', async () => {
    await open('admin');
    rowButtons()[1].click();
    await settle();
    // The warning that it is the only complete one.
    expect(page.querySelector('dialog [role=status]')).not.toBeNull();
    await type('sho');
    submit();
    await settle();
    expect(api.deleteStackBackup).not.toHaveBeenCalled();

    api.deleteStackBackup.mockRejectedValueOnce({ status: 409, error: { title: 'The backup is in use', detail: 'operation 12' } });
    await type('shop');
    submit();
    await settle();
    expect(page.querySelector('dialog[open] [role=alert]')?.textContent).toContain('The backup is in use');

    api.deleteStackBackup.mockResolvedValueOnce({ ...BACKUP, status: 'deleting', deletable: false });
    submit();
    await settle();
    expect(api.deleteStackBackup).toHaveBeenLastCalledWith('b1');
    expect(page.querySelector('dialog[open]')).toBeNull();
    expect(api.backups).toHaveBeenCalledTimes(2);
  });
});
