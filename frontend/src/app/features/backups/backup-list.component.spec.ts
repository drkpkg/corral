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

describe('what can be done with a backup in its list', () => {
  const api = { backups: vi.fn(), deleteStackBackup: vi.fn(), verifyStackBackup: vi.fn() };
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

  it('says that a check could not confirm a backup, in red only when its level went down', async () => {
    await open('operator');
    for (const [status, tone] of [['readable', 'text-warning'], ['stored', 'text-danger']]) {
      api.backups.mockResolvedValue({ backups: [{ ...BACKUP, status, check_error: 'nas did not answer\nmore' }], time_zone: 'UTC' });
      fixture = TestBed.createComponent(BackupListComponent);
      fixture.componentRef.setInput('heading', 'Backups');
      page = fixture.nativeElement;
      await settle();
      const line = [...page.querySelectorAll('tbody span')].filter((span) => span.textContent!.endsWith('nas did not answer')).at(-1)!;
      expect(line.textContent).toMatch(/could not confirm|no pudo confirmar/);
      expect([...line.classList]).toContain(tone);
    }
  });

  it('tells the temporary copy of a stack that is gone', async () => {
    await open('operator');
    expect(page.querySelector('corral-alert')).toBeNull();
    api.backups.mockResolvedValue({
      backups: [BACKUP], time_zone: 'UTC',
      copies_left: [{ id: 'c1', stack: 'shop', stack_deleted: true, backup: 'b1', member: 'gb', status: 'left', since: '2026-12-20T03:00:00Z',
        error: 'gb did not answer\nmore', operation: 31 }],
    });
    fixture = TestBed.createComponent(BackupListComponent);
    fixture.componentRef.setInput('heading', 'Backups');
    page = fixture.nativeElement;
    await settle();
    const alert = page.querySelector('corral-alert')!;
    expect(alert.textContent).toMatch(/shop.*gb.*gb did not answer/s);
    expect(alert.textContent).not.toContain('more');
    expect(alert.querySelector('a')!.getAttribute('href')).toBe('/operations/31');
  });

  it('offers to delete it to an admin only, and does not link to a stack that is gone', async () => {
    await open('operator');
    expect(rowButtons().length).toBe(2);
    expect(page.querySelector('a[href="/stacks/shop"]')).toBeNull();
    TestBed.resetTestingModule();
    await open('admin');
    expect(rowButtons().length).toBe(3);
  });

  it('deletes it once the stack name is typed, and keeps a refusal inside the dialog', async () => {
    await open('admin');
    rowButtons()[2].click();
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

  it('verifies it, and past an unknown spool only once that is accepted', async () => {
    await open('operator');
    rowButtons()[1].click();
    await settle();
    const confirm = page.querySelector('dialog[open] button[corralButton=primary]') as HTMLButtonElement;
    const spool = { member: 'gb', volume: null, needed: 1024 ** 3, free: null, accepted: false };
    api.verifyStackBackup.mockRejectedValueOnce({ status: 409, error: { title: 'Cannot be verified now', problems: ['free space unknown'], spool } });
    confirm.click();
    await settle();
    expect(api.verifyStackBackup).toHaveBeenLastCalledWith('b1', false);
    expect(confirm.disabled).toBe(true);

    api.verifyStackBackup.mockResolvedValueOnce({ ...BACKUP, verifying: true });
    (page.querySelector('dialog[open] input[type=checkbox]') as HTMLInputElement).click();
    await settle();
    confirm.click();
    await settle();
    expect(api.verifyStackBackup).toHaveBeenLastCalledWith('b1', true);
    expect(page.querySelector('dialog[open]')).toBeNull();
  });

  it('lists every reason it cannot be verified now', async () => {
    await open('operator');
    rowButtons()[1].click();
    await settle();
    api.verifyStackBackup.mockRejectedValueOnce({ status: 409, error: { title: 'Cannot be verified now', problems: ['web takes a GPU', 'no room in pool'], spool: null } });
    (page.querySelector('dialog[open] button[corralButton=primary]') as HTMLButtonElement).click();
    await settle();
    const alert = page.querySelector('dialog[open] [role=alert]')!.textContent;
    expect(alert).toContain('web takes a GPU');
    expect(alert).toContain('no room in pool');
  });
});
