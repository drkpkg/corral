import { signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { JoinOptions } from '../../core/api-types';
import { ApiService } from '../../core/api.service';
import { AuthService } from '../../core/auth.service';
import { ClusterStore } from '../../core/cluster.store';
import { NodesPage } from './nodes.page';

describe('the nodes page', () => {
  const pending: JoinOptions = { status: 'ok', member_config: [], pending: [{ name: 'rocket', expires_at: '2026-12-24T12:00:00Z', created_at: '2026-12-23T12:00:00Z' }] };
  const api = { joinOptions: vi.fn(), revokeJoin: vi.fn() };
  const store = {
    acquire: () => () => undefined, refresh: async () => undefined,
    members: signal(null), nodes: signal([]), stacks: signal([]),
  };
  let fixture: ComponentFixture<NodesPage>;
  let page: HTMLElement;

  async function settle(): Promise<void> {
    await new Promise((resolve) => setTimeout(resolve));
    await fixture.whenStable();
  }

  it('keeps a revoke busy until the pending tokens were read again', async () => {
    api.joinOptions.mockResolvedValueOnce(pending);
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        { provide: ApiService, useValue: api },
        { provide: AuthService, useValue: { can: () => true } },
        { provide: ClusterStore, useValue: store },
      ],
    });
    fixture = TestBed.createComponent(NodesPage);
    page = fixture.nativeElement;
    await settle();

    let answer: (options: JoinOptions) => void = () => undefined;
    api.joinOptions.mockReturnValueOnce(new Promise<JoinOptions>((resolve) => (answer = resolve)));
    api.revokeJoin.mockResolvedValue(undefined);
    const revoke = page.querySelector('section button[corralButton]') as HTMLButtonElement;
    revoke.click();
    await settle();
    expect(api.joinOptions).toHaveBeenCalledTimes(2);
    expect(revoke.disabled).toBe(true);
    revoke.click();
    await settle();
    expect(api.revokeJoin).toHaveBeenCalledTimes(1);

    answer({ status: 'ok', member_config: [], pending: [] });
    await settle();
    expect(page.querySelector('section button[corralButton]')).toBeNull();
  });
});
