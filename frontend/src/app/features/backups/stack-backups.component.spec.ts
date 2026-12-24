import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { StackSchedule } from '../../core/api-types';
import { ApiService } from '../../core/api.service';
import { AuthService } from '../../core/auth.service';
import { StackBackupsComponent } from './stack-backups.component';

const SCHEDULE: StackSchedule = {
  schedule: '0 3 * * *', target: 'nas', time_zone: 'America/La_Paz', next_at: '2026-12-24T07:00:00+00:00',
  running: null, waiting: null, last: null, attention: null, retention: { daily: 7 },
  pre: [{ service: 'db', exec: ['pg_dump', 'shop'], timeout: '10m' }],
  check: { schedule: '0 5 * * 0', next_at: null, last: null }, prune: { next_at: null, last: null },
  verify: { level: 'readable', before_delete: true, blocked: [] },
};

describe("a stack's backups", () => {
  it('shows its schedule in the zone of the host, and backs up by hand to the target it declares', async () => {
    HTMLDialogElement.prototype.showModal = function (this: HTMLDialogElement) {
      this.setAttribute('open', '');
    };
    const api = {
      stackBackups: vi.fn().mockResolvedValue({ backups: [], volumes: ['data'], schedule: SCHEDULE, runs: [] }),
      backupTargets: vi.fn().mockResolvedValue({ targets: [{ name: 'cloud' }, { name: 'nas' }] }),
      createStackBackup: vi.fn().mockRejectedValue({ status: 409, error: { title: 'Service missing' } }),
    };
    TestBed.configureTestingModule({
      providers: [provideRouter([]), { provide: ApiService, useValue: api }, { provide: AuthService, useValue: { can: () => true } }],
    });
    const fixture = TestBed.createComponent(StackBackupsComponent);
    fixture.componentRef.setInput('stack', 'shop');
    const page: HTMLElement = fixture.nativeElement;
    const settle = async () => {
      await new Promise((resolve) => setTimeout(resolve));
      await fixture.whenStable();
    };
    await settle();
    expect(page.querySelector('corral-backup-schedule time')?.textContent).toContain('03:00 (America/La_Paz)');

    (page.querySelector('button[section-actions]') as HTMLButtonElement).click();
    await settle();
    expect(page.querySelector('dialog[open]')?.textContent).toContain('pg_dump shop');
    page.querySelector('dialog[open] form')!.dispatchEvent(new Event('submit'));
    await settle();
    expect(api.createStackBackup).toHaveBeenCalledWith('shop', 'nas');
  });
});
