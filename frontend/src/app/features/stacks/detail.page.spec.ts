import { ComponentFixture, TestBed } from '@angular/core/testing';
import { Router, provideRouter } from '@angular/router';

import { Stack, StackDeletion } from '../../core/api-types';
import { ApiService } from '../../core/api.service';
import { AuthService } from '../../core/auth.service';
import { setLang } from '../../core/i18n';
import { StackDetailPage } from './detail.page';

const DELETION: StackDeletion = {
  plan: 'p1', status: 'running', asked: 'verified', backup: 'b1', destroying: false, operation: 12, error: null,
  created_at: '2026-12-20T03:00:00Z', finished_at: null,
};
// An ingress has no backups section, which would read on its own.
const stack = (deletion: StackDeletion | null) =>
  ({ id: 's1', name: 'shop', project: 'default', role: 'ingress', status: 'deleting', latest_revision: 1, deletion }) as Stack;

describe("a stack's page while it is deleted", () => {
  const api = { stack: vi.fn(), revisions: vi.fn(), plan: vi.fn() };
  let fixture: ComponentFixture<StackDetailPage>;
  let page: HTMLElement;

  beforeEach(() => {
    vi.useFakeTimers();
    vi.resetAllMocks();
    setLang('en');
    api.revisions.mockResolvedValue({ revisions: [] });
    TestBed.configureTestingModule({
      providers: [provideRouter([]), { provide: ApiService, useValue: api }, { provide: AuthService, useValue: { can: () => true } }],
    });
    vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);
    fixture = TestBed.createComponent(StackDetailPage);
    fixture.componentRef.setInput('name', 'shop');
    page = fixture.nativeElement;
  });
  afterEach(() => vi.useRealTimers());

  async function pass(ms: number): Promise<void> {
    fixture.detectChanges();
    await vi.advanceTimersByTimeAsync(ms);
    fixture.detectChanges();
  }

  it('says the last backup is being made, then leaves once the stack is gone', async () => {
    api.stack.mockResolvedValueOnce(stack(DELETION)).mockRejectedValue({ status: 404, error: { title: 'No such stack' } });
    await pass(0);
    expect(page.textContent).toContain('Nothing has been deleted');
    expect(page.querySelector('a[href="/operations/12"]')).not.toBeNull();
    await pass(5000);
    expect(TestBed.inject(Router).navigate).toHaveBeenCalledWith(['/stacks']);
  });

  it('shows why a delete stopped, and reads no more', async () => {
    api.stack.mockResolvedValue(stack({ ...DELETION, status: 'failed', error: 'nas did not answer' }));
    await pass(0);
    expect(page.querySelector('[role=alert]')?.textContent).toContain('nas did not answer');
    await pass(20_000);
    expect(api.stack).toHaveBeenCalledTimes(1);
  });
});
