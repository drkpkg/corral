import { signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { ApiService } from '../../core/api.service';
import { AuthService } from '../../core/auth.service';
import { ClusterStore, InstanceRow } from '../../core/cluster.store';
import { InstanceListPage } from './list.page';

function row(name: string): InstanceRow {
  return {
    key: `default/${name}`,
    inventory: { project: 'default', name, member: 'gb', type: 'container', status: 'Stopped', image: null, limits: {}, stack: null, managed: false, networks: [], copy_of: null },
    live: null, cpuPercent: null, memoryUsed: null, memoryLimit: null, unlimitedMemory: true, addresses: [],
  };
}

describe('the instance list', () => {
  const api = { instanceDelete: vi.fn() };
  let read: () => void = () => undefined;
  const store = {
    acquire: () => () => undefined,
    refresh: vi.fn(() => new Promise<void>((resolve) => (read = resolve))),
    inventory: signal(null), error: signal(''), stacks: signal([]), loadedAt: signal(null),
    instanceRows: signal([row('web')]),
  };
  let fixture: ComponentFixture<InstanceListPage>;
  let page: HTMLElement;

  beforeEach(async () => {
    vi.clearAllMocks();
    // jsdom has no modal dialogs.
    HTMLDialogElement.prototype.showModal = function (this: HTMLDialogElement) {
      this.setAttribute('open', '');
    };
    HTMLDialogElement.prototype.close = function (this: HTMLDialogElement) {
      this.removeAttribute('open');
      this.dispatchEvent(new Event('close'));
    };
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        { provide: ApiService, useValue: api },
        { provide: AuthService, useValue: { can: () => true } },
        { provide: ClusterStore, useValue: store },
      ],
    });
    fixture = TestBed.createComponent(InstanceListPage);
    page = fixture.nativeElement;
    await settle();
  });

  async function settle(): Promise<void> {
    await new Promise((resolve) => setTimeout(resolve));
    await fixture.whenStable();
  }

  it('only shows a temporary copy, with a link to the stack it copies', async () => {
    const copy = row('shop-web-v1');
    store.instanceRows.set([{ ...copy, inventory: { ...copy.inventory, managed: true, stack: 'c1', copy_of: { id: 's1', name: 'shop' } } }]);
    await settle();
    const cells = page.querySelector('corral-instance-table tbody tr')!;
    expect(cells.querySelector('a[href="/stacks/shop"]')).not.toBeNull();
    expect(cells.querySelectorAll('button, input').length).toBe(0);
    store.instanceRows.set([row('web')]);
  });

  it('keeps the delete dialog busy until the list was read again', async () => {
    api.instanceDelete.mockResolvedValue({ outcome: 'failed', message: 'Instance is busy' });
    (page.querySelector('corral-instance-table tbody button[corralButton=ghost]') as HTMLButtonElement).click();
    await settle();
    const confirm = page.querySelector('#confirm-removal') as HTMLInputElement;
    confirm.value = 'web';
    confirm.dispatchEvent(new Event('input'));
    await settle();
    const submit = confirm.form!.querySelector('button[type=submit]') as HTMLButtonElement;
    submit.click();
    await settle();

    expect(store.refresh).toHaveBeenCalledTimes(1);
    const dialog = confirm.closest('dialog')!;
    expect(dialog.getAttribute('aria-busy')).toBe('true');
    expect(submit.disabled).toBe(true);
    submit.click();
    await settle();
    expect(api.instanceDelete).toHaveBeenCalledTimes(1);

    read();
    await settle();
    expect(dialog.getAttribute('aria-busy')).toBeNull();
    expect(dialog.open).toBe(true);
    expect(dialog.textContent).toContain('Instance is busy');
  });
});
