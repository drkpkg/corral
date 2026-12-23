import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { ApiService } from '../../core/api.service';
import { AuthService } from '../../core/auth.service';
import { BackupsPage } from './backups.page';

const TARGET = { kind: 'ftp', prefix: 'corral', encrypted: true, insecure: false, settings: {}, checked_at: null, check_error: null };

describe('deleting a backup target', () => {
  it('names the stacks whose scheduled backups stop, and only when there are some', async () => {
    HTMLDialogElement.prototype.showModal = function (this: HTMLDialogElement) {
      this.setAttribute('open', '');
    };
    const api = {
      backupTargets: vi.fn().mockResolvedValue({
        targets: [{ ...TARGET, name: 'nas', used_by: ['shop', 'wiki'] }, { ...TARGET, name: 'old', used_by: [] }],
        kinds: {}, recovery_key: { exists: true, downloaded_at: '2026-12-10T03:00:00+00:00' },
      }),
      backups: vi.fn().mockResolvedValue({ backups: [], time_zone: 'UTC' }),
    };
    TestBed.configureTestingModule({
      providers: [provideRouter([]), { provide: ApiService, useValue: api }, { provide: AuthService, useValue: { can: () => true } }],
    });
    const fixture = TestBed.createComponent(BackupsPage);
    const page: HTMLElement = fixture.nativeElement;
    const settle = async () => {
      await new Promise((resolve) => setTimeout(resolve));
      await fixture.whenStable();
    };
    await settle();
    const ask = async (name: string) => {
      const row = [...page.querySelectorAll('tbody tr')].find((tr) => tr.textContent?.includes(name))!;
      [...row.querySelectorAll('button')].at(-1)!.click();
      await settle();
      return page.querySelector('dialog[open]')?.textContent ?? '';
    };
    expect(await ask('nas')).toContain('shop, wiki');
    expect(page.querySelector('dialog[open] [role=status]')).not.toBeNull();
    await ask('old');
    expect(page.querySelector('dialog[open] [role=status]')).toBeNull();
  });
});
