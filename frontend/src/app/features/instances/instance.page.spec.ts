import { provideHttpClient } from '@angular/common/http';
import { signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { InstanceDetail, MonitorInstance, MonitorSample } from '../../core/api-types';
import { ApiService } from '../../core/api.service';
import { AuthService } from '../../core/auth.service';
import { EventsService } from '../../core/events.service';
import { t } from '../../core/i18n';
import { MonitorService } from '../../core/monitor.service';
import { formatBytes } from '../../shared/format';
import { InstancePage } from './instance.page';

class FakeSocket {
  onopen: (() => void) | null = null;
  onmessage: ((event: { data: string }) => void) | null = null;
  onclose: ((event: { code: number }) => void) | null = null;
  close(): void {}
}

describe('the instance page', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    vi.stubGlobal('WebSocket', FakeSocket);
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.useRealTimers();
  });

  it('reads no more once it is gone, even when a read was in flight', async () => {
    let fail: (reason: Error) => void = () => undefined;
    const api = {
      instance: vi.fn(() => new Promise((_, reject) => (fail = reject))),
      instanceHistory: vi.fn(async () => ({ actions: [] })),
    };
    TestBed.configureTestingModule({
      providers: [provideRouter([]), provideHttpClient(), { provide: ApiService, useValue: api }],
    });
    const fixture = TestBed.createComponent(InstancePage);
    fixture.componentRef.setInput('project', 'default');
    fixture.componentRef.setInput('name', 'web');
    fixture.detectChanges();
    expect(api.instance).toHaveBeenCalledTimes(1);

    fixture.destroy();
    fail(new Error('the page left'));
    await vi.advanceTimersByTimeAsync(30000);
    expect(api.instance).toHaveBeenCalledTimes(1);
  });
});

const GiB = 1024 ** 3;

function detail(): InstanceDetail {
  return {
    project: 'default', name: 'web', type: 'container', status: 'Running', member: 'gb', description: '',
    created_at: '2026-12-01T12:00:00Z', managed: false, stack: null, image: null, config: {}, environment_keys: [],
    devices: {}, own_devices: [], profiles: [],
    state: {
      status: 'Running', pid: 1, processes: 17, cpu_usage_ns: 0, memory_usage: 0, memory_peak: 0, memory_total: 0,
      disk: { root: 4 * GiB }, network: {},
    },
    snapshots: [], backups: [], warnings: [], displays: [], copy_of: null,
  };
}

function sample(): MonitorSample {
  const web: MonitorInstance = {
    project: 'default', name: 'web', member: 'gb', type: 'container', cpu: 0.5, cpus: 2, memory_used: GiB, memory_total: 2 * GiB,
    processes: 42, oom_kills: 0, disk_root: 5 * GiB, rx: 1000, tx: 2000, read: 4096, written: 8192,
  };
  return { at: 1, status: 'ok', members: {}, instances: { 'default/web': web } };
}

describe('the instance summary', () => {
  const api = { instance: vi.fn(), instanceHistory: vi.fn(), instanceState: vi.fn(), configKeys: vi.fn(), fileStat: vi.fn() };
  const monitor = {
    acquire: () => () => undefined, latest: signal<MonitorSample | null>(null), stale: signal(false),
    sampleAt: signal<number | null>(null), instanceSeries: () => [],
  };
  let fixture: ComponentFixture<InstancePage>;
  let page: HTMLElement;

  beforeEach(async () => {
    vi.resetAllMocks();
    api.instance.mockResolvedValue(detail());
    api.instanceHistory.mockResolvedValue({ actions: [] });
    api.configKeys.mockResolvedValue({ status: 'unknown', reason: 'not read' });
    api.fileStat.mockResolvedValue({ path: '/', type: 'directory', mode: '0755', uid: '0', gid: '0', modified: null, size: null, entries: [] });
    monitor.latest.set(sample());
    monitor.stale.set(false);
    monitor.sampleAt.set(Date.now());
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        { provide: ApiService, useValue: api },
        { provide: AuthService, useValue: { can: () => true } },
        { provide: MonitorService, useValue: monitor },
        { provide: EventsService, useValue: { acquire: () => () => undefined, items: signal([]) } },
      ],
    });
    fixture = TestBed.createComponent(InstancePage);
    fixture.componentRef.setInput('project', 'default');
    fixture.componentRef.setInput('name', 'web');
    page = fixture.nativeElement;
    await settle();
  });

  async function settle(): Promise<void> {
    await new Promise((resolve) => setTimeout(resolve));
    await fixture.whenStable();
  }

  function fact(label: string): string {
    const term = [...page.querySelectorAll('dt')].find((dt) => dt.textContent?.trim() === label)!;
    return term.nextElementSibling!.textContent!.trim();
  }

  it('offers no action, terminal or files on a temporary copy', async () => {
    const actions = () => page.querySelectorAll('header button, header a[target=_blank]').length;
    const files = () => [...page.querySelectorAll('[role=tab]')].some((tab) => tab.textContent?.includes(t().instance.tabs.files));
    expect([actions() > 0, files()]).toEqual([true, true]);
    api.instance.mockResolvedValue({ ...detail(), managed: true, stack: { id: 'c1', name: null }, copy_of: { id: 's1', name: 'shop' } });
    fixture.destroy();
    fixture = TestBed.createComponent(InstancePage);
    fixture.componentRef.setInput('project', 'default');
    fixture.componentRef.setInput('name', 'shop-web-v1');
    page = fixture.nativeElement;
    await settle();
    expect(page.querySelector('header a[href="/stacks/shop"]')).not.toBeNull();
    expect([actions(), files()]).toEqual([0, false]);
  });

  it('greys the root disk card and drops the live process count once the last sample is old', async () => {
    const disk = page.querySelectorAll('corral-metric-card')[2];
    const rates = t().instance.summary.io(`${formatBytes(4096)}/s`, `${formatBytes(8192)}/s`);
    const old = t().common.lastReading('').trim();
    expect(disk.classList).not.toContain('bg-canvas');
    expect(disk.textContent).toContain(rates);
    expect(fact(t().instance.summary.processes)).toBe('42');

    monitor.stale.set(true);
    await settle();
    expect(disk.classList).toContain('bg-canvas');
    expect(disk.textContent).toContain(old);
    expect(disk.textContent).not.toContain(rates);
    // What the page itself read, which the connection banner answers for.
    expect(fact(t().instance.summary.processes)).toBe('17');
  });

  it('keeps the files tab once it was opened, so a look at another tab loses no edit', async () => {
    expect(page.querySelector('corral-instance-files')).toBeNull();
    expect(api.fileStat).not.toHaveBeenCalled();
    (page.querySelector('#tab-files') as HTMLButtonElement).click();
    await settle();
    const files = page.querySelector('corral-instance-files') as HTMLElement;
    expect(files.hidden).toBe(false);

    (page.querySelector('#tab-summary') as HTMLButtonElement).click();
    await settle();
    expect(page.querySelector('corral-instance-files')).toBe(files);
    expect(files.hidden).toBe(true);
    expect(api.fileStat).toHaveBeenCalledTimes(1);
  });

  it('does not call an unanswered state change a refusal by Incus', async () => {
    api.instanceState.mockRejectedValueOnce({ status: 0, error: new ProgressEvent('error') });
    (page.querySelector('header button') as HTMLButtonElement).click();
    await settle();
    const alert = page.querySelector('[role=alert]')!.textContent!;
    expect(alert).toContain(t().common.noAnswer);
    expect(alert).not.toContain(t().common.incusRefused);
  });
});
