import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { Operation } from '../../core/api-types';
import { ApiService } from '../../core/api.service';
import { AuthService } from '../../core/auth.service';
import { setLang } from '../../core/i18n';
import { OperationPage } from './operation.page';

const STORED: Operation = {
  id: 12, kind: 'backup-store', status: 'completed', plan: null, restore: null, deletion: 'p1', verification: null, next: null, stopped: null,
  stack: 'shop', error: null, created_by: 'ana', created_at: '2026-12-20T03:00:00Z', started_at: null, finished_at: null, steps: [],
};

describe('the page of an operation of a delete', () => {
  let fixture: ComponentFixture<OperationPage>;
  let page: HTMLElement;

  async function open(operation: Operation): Promise<void> {
    setLang('en');
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]), { provide: ApiService, useValue: { operation: async () => operation } },
        { provide: AuthService, useValue: { can: () => true } },
      ],
    });
    fixture = TestBed.createComponent(OperationPage);
    fixture.componentRef.setInput('id', `${operation.id}`);
    page = fixture.nativeElement;
    await fixture.whenStable();
    await new Promise((resolve) => setTimeout(resolve));
    await fixture.whenStable();
  }

  const stackLink = () => page.querySelector('a[href="/stacks/shop"]');

  it('says that the delete stopped after an operation that completed, and links to the stack that is still there', async () => {
    await open({ ...STORED, stopped: { status: 'failed', error: 'Cannot be verified now: no memory' } });
    expect(page.textContent).toContain('Nothing of the stack was deleted.');
    expect(page.textContent).toContain('Cannot be verified now: no memory');
    expect(stackLink()).not.toBeNull();
  });

  it('says nothing of it, and links to no stack that is about to go, when the delete goes on', async () => {
    await open({ ...STORED, next: 13 });
    expect(page.textContent).not.toContain('Nothing of the stack was deleted.');
    expect(stackLink()).toBeNull();
  });
});
