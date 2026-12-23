import { ComponentFixture, TestBed } from '@angular/core/testing';
import { Router, provideRouter } from '@angular/router';

import { Plan } from '../../core/api-types';
import { ApiService } from '../../core/api.service';
import { AuthService } from '../../core/auth.service';
import { setLang } from '../../core/i18n';
import { PlanPage } from './plan.page';

function plan(kind: Plan['kind']): Plan {
  return {
    id: 'p1', kind, status: 'ready', hash: 'h', member: 'gb', revision: kind === 'delete' ? null : 2, from_revision: 1,
    stack: 'shop', project: 'default', created_by: 'ana', created_at: '2026-12-01T12:00:00Z', notes: [], books: {},
    actions: kind === 'delete'
      ? [
          { action: 'delete-instance', target: 'shop-web-1', summary: '- web: delete instance shop-web-1', timeout: 60 },
          { action: 'delete-volume', target: 'shop-data', summary: '- volume data: delete shop-data', timeout: 60 },
        ]
      : [{ action: 'update-instance', target: 'shop-web-1', summary: '~ web: limits.cpu 2 → 4', timeout: 60 }],
  };
}

describe('a plan', () => {
  const api = { getPlan: vi.fn(), apply: vi.fn(async () => ({ id: 'op1' })) };
  let fixture: ComponentFixture<PlanPage>;
  let page: HTMLElement;

  async function open(which: Plan): Promise<void> {
    vi.clearAllMocks();
    api.getPlan.mockResolvedValue(which);
    TestBed.configureTestingModule({
      providers: [provideRouter([]), { provide: ApiService, useValue: api }, { provide: AuthService, useValue: { can: () => true } }],
    });
    vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);
    fixture = TestBed.createComponent(PlanPage);
    fixture.componentRef.setInput('id', 'p1');
    page = fixture.nativeElement;
    await settle();
  }

  async function settle(): Promise<void> {
    await new Promise((resolve) => setTimeout(resolve));
    await fixture.whenStable();
  }

  async function type(value: string): Promise<void> {
    const input = page.querySelector('#confirm-stack') as HTMLInputElement;
    input.value = value;
    input.dispatchEvent(new Event('input'));
    await settle();
  }

  it('says what a delete destroys, and applies it only once the stack name is typed', async () => {
    await open(plan('delete'));
    const lost = [...page.querySelectorAll('ul li.text-danger')].map((item) => item.textContent);
    expect(lost.length).toBe(2);
    expect(lost[0]).toContain('shop-web-1');
    expect(lost[1]).toContain('shop-data');

    const apply = page.querySelector('button[corralButton=danger]') as HTMLButtonElement;
    await type('sho');
    expect(apply.disabled).toBe(true);
    // Enter in the field submits the form whatever the button says.
    page.querySelector('form')!.dispatchEvent(new Event('submit'));
    await settle();
    expect(api.apply).not.toHaveBeenCalled();

    await type('shop');
    expect(apply.disabled).toBe(false);
    apply.click();
    await settle();
    expect(api.apply).toHaveBeenCalledWith('p1');
  });

  it('does not call a change of backups no change, and still applies it', async () => {
    setLang('en');
    await open({ ...plan('apply'), actions: [], notes: ['backups: `0 3 * * *` to nas'] });
    expect(page.textContent).toContain('puts revision 2 into effect');
    (page.querySelector('button[corralButton=primary]') as HTMLButtonElement).click();
    await settle();
    expect(api.apply).toHaveBeenCalledWith('p1');
    TestBed.resetTestingModule();
    await open({ ...plan('apply'), actions: [], from_revision: 2, notes: ['backups: `0 3 * * *` to nas'] });
    expect(page.textContent).toContain('No changes');
  });

  it('applies a change plan with one click', async () => {
    await open(plan('apply'));
    expect(page.querySelector('#confirm-stack')).toBeNull();
    (page.querySelector('button[corralButton=primary]') as HTMLButtonElement).click();
    await settle();
    expect(api.apply).toHaveBeenCalledWith('p1');
  });
});
