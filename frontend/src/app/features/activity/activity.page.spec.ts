import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { ApiService } from '../../core/api.service';
import { AuthService } from '../../core/auth.service';
import { EventsService } from '../../core/events.service';
import { ActivityPage } from './activity.page';

describe('the activity', () => {
  const event = (stack: string) => ({ kind: 'operation', operation_kind: 'apply', at: '2026-12-16T00:00:00Z', stack, id: 3, status: 'completed', created_by: 'ana' });
  const row = (name: string, status: string) => ({ id: name, name, status, created_at: '2026-12-10T00:00:00Z' });

  async function open(allStacks: () => Promise<unknown>): Promise<HTMLElement> {
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        { provide: ApiService, useValue: { activity: async () => ({ events: [event('shop'), event('old')] }), allStacks } },
        { provide: AuthService, useValue: { can: () => true } },
        { provide: EventsService, useValue: { acquire: () => () => undefined, items: signal([]), status: signal(null) } },
      ],
    });
    const fixture = TestBed.createComponent(ActivityPage);
    await new Promise((resolve) => setTimeout(resolve));
    await fixture.whenStable();
    return fixture.nativeElement;
  }

  const links = (page: HTMLElement) => [...page.querySelectorAll('a[href^="/stacks/"]')].map((a) => a.getAttribute('href'));

  it('links a stack that exists, and only names one that was deleted', async () => {
    const page = await open(async () => ({ stacks: [row('shop', 'active'), row('old', 'deleted')] }));
    expect(links(page)).toEqual(['/stacks/shop']);
    expect(page.textContent).toContain('old');
    expect(page.querySelectorAll('ol corral-badge').length).toBe(1);
  });

  it('still shows the events when the stacks cannot be read', async () => {
    const page = await open(async () => Promise.reject(new Error('x')));
    expect(page.textContent).toContain('shop');
    expect(links(page)).toEqual([]);
  });
});
