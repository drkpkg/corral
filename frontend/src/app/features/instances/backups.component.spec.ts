import { ComponentFixture, TestBed } from '@angular/core/testing';

import { InstanceDetail } from '../../core/api-types';
import { ApiService } from '../../core/api.service';
import { AuthService } from '../../core/auth.service';
import { InstanceBackupsComponent } from './backups.component';
import { InstanceActions } from './instance-actions';

describe('the backups tab', () => {
  const api = { backupDelete: vi.fn(), backupExportUrl: () => '/export' };
  let fixture: ComponentFixture<InstanceBackupsComponent>;
  let page: HTMLElement;

  async function settle(): Promise<void> {
    await new Promise((resolve) => setTimeout(resolve));
    await fixture.whenStable();
  }

  it('asks before it deletes a backup', async () => {
    // jsdom has no modal dialogs.
    HTMLDialogElement.prototype.showModal = function (this: HTMLDialogElement) {
      this.setAttribute('open', '');
    };
    HTMLDialogElement.prototype.close = function (this: HTMLDialogElement) {
      this.removeAttribute('open');
      this.dispatchEvent(new Event('close'));
    };
    api.backupDelete.mockResolvedValue({ outcome: 'succeeded', message: '' });
    TestBed.configureTestingModule({
      providers: [InstanceActions, { provide: ApiService, useValue: api }, { provide: AuthService, useValue: { can: () => true } }],
    });
    fixture = TestBed.createComponent(InstanceBackupsComponent);
    page = fixture.nativeElement;
    fixture.componentRef.setInput('detail', {
      project: 'default', name: 'web', config: {}, snapshots: [],
      backups: [{ name: 'before-upgrade', created_at: '2026-12-01T03:00:00Z', expires_at: null }],
    } as unknown as InstanceDetail);
    await settle();

    (page.querySelector('li button') as HTMLButtonElement).click();
    await settle();
    expect(api.backupDelete).not.toHaveBeenCalled();

    (page.querySelector('dialog[open] button[corralButton=danger]') as HTMLButtonElement).click();
    await settle();
    expect(api.backupDelete).toHaveBeenCalledWith('default', 'web', 'before-upgrade');
    expect(page.querySelector('dialog[open]')).toBeNull();
  });
});
