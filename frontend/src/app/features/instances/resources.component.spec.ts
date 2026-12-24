import { ComponentFixture, TestBed } from '@angular/core/testing';

import { InstanceDetail } from '../../core/api-types';
import { ApiService } from '../../core/api.service';
import { InstanceActions } from './instance-actions';
import { InstanceResourcesComponent } from './resources.component';

function detail(config: Record<string, string>): InstanceDetail {
  return {
    project: 'default', name: 'web', type: 'container', status: 'Running', member: 'gb', description: '',
    created_at: '2026-12-01T12:00:00Z', managed: false, stack: null, image: null, config, environment_keys: [],
    devices: {}, own_devices: [], profiles: [], state: {} as InstanceDetail['state'], snapshots: [], backups: [],
    warnings: [], displays: [], copy_of: null,
  };
}

describe('the config editor', () => {
  const api = { instanceConfig: vi.fn(), configKeys: vi.fn(async () => ({ keys: [] })) };
  let fixture: ComponentFixture<InstanceResourcesComponent>;
  let page: HTMLElement;

  async function show(next: InstanceDetail): Promise<void> {
    fixture.componentRef.setInput('detail', next);
    fixture.componentRef.setInput('editable', true);
    await settle();
  }

  async function settle(): Promise<void> {
    await new Promise((resolve) => setTimeout(resolve));
    await fixture.whenStable();
  }

  const value = () => page.querySelector('input.max-w-md') as HTMLInputElement | null;
  const save = () => page.querySelector('button[corralButton=primary]') as HTMLButtonElement;

  it('keeps the edit and its mode when the save is refused, and leaves it once Incus takes it', async () => {
    TestBed.configureTestingModule({ providers: [InstanceActions, { provide: ApiService, useValue: api }] });
    fixture = TestBed.createComponent(InstanceResourcesComponent);
    page = fixture.nativeElement;
    // As the page does after every action: the instance is read again, the same or changed.
    let stored: Record<string, string> = { 'limits.cpu': '2' };
    TestBed.inject(InstanceActions).reread = async () => fixture.componentRef.setInput('detail', detail({ ...stored }));
    await show(detail(stored));

    (page.querySelector('button') as HTMLButtonElement).click();
    await settle();
    value()!.value = '4';
    value()!.dispatchEvent(new Event('input'));
    await settle();

    api.instanceConfig.mockResolvedValueOnce({ outcome: 'failed', message: 'Invalid value for limits.cpu' });
    save().click();
    await settle();
    expect(api.instanceConfig).toHaveBeenCalledWith('default', 'web', { set: { 'limits.cpu': '4' }, unset: [] });
    expect(value()?.value).toBe('4');
    expect(page.querySelector('[role=alert]')?.textContent).toContain('Invalid value for limits.cpu');

    api.instanceConfig.mockResolvedValueOnce({ outcome: 'succeeded', message: '' });
    stored = { 'limits.cpu': '4' };
    save().click();
    await settle();
    expect(value()).toBeNull();
    expect(page.textContent).toContain('limits.cpu');
    expect(page.querySelector('[role=alert]')).toBeNull();
  });
});
