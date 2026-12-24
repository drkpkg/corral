import { HttpErrorResponse, provideHttpClient } from '@angular/common/http';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { ApiService } from './api.service';
import { startClock } from './clock';
import { ClusterStore } from './cluster.store';
import { ConnectionService } from './connection.service';
import { STALE_MS } from './monitor.service';

class FakeSocket {
  static opened: FakeSocket[] = [];
  onopen: (() => void) | null = null;
  onmessage: ((event: { data: string }) => void) | null = null;
  onclose: ((event: { code: number }) => void) | null = null;

  constructor(readonly url: string) {
    FakeSocket.opened.push(this);
  }

  close(): void {
    this.onclose?.({ code: 1000 });
  }

  send(at: number): void {
    const sample = {
      at, status: 'ok',
      members: { gb: { status: 'ok', memory_total: 100, memory_used: 40, threads: 8, instances_cpu: 2 } },
      instances: { 'default/web': { project: 'default', name: 'web', member: 'gb', cpu: 1, cpus: 2, memory_used: 512 } },
    };
    this.onmessage?.({ data: JSON.stringify({ type: 'sample', sample }) });
  }
}

describe('the cluster store', () => {
  const api = {
    cluster: vi.fn(async () => ({ name: 'lab' })),
    members: vi.fn(async () => ({ status: 'ok', members: [{ name: 'gb', status: 'Online', roles: [], groups: [], message: '' }], quorum: null })),
    inventory: vi.fn(async () => ({
      status: 'ok', volumes: [], networks: [],
      instances: [{ project: 'default', name: 'web', member: 'gb', type: 'container', status: 'Running', image: null, limits: {}, stack: null, managed: false, networks: [], copy_of: null }],
    })),
    stacks: vi.fn(async () => ({ stacks: [], copies_left: [] })),
    warnings: vi.fn(async () => ({ status: 'ok', warnings: [] })),
  };
  let store: ClusterStore;
  let release: () => void;
  let stopClock: () => void;

  beforeEach(async () => {
    FakeSocket.opened = [];
    vi.clearAllMocks();
    vi.useFakeTimers({ now: new Date('2026-12-01T12:00:00Z') });
    vi.stubGlobal('WebSocket', FakeSocket);
    TestBed.configureTestingModule({
      providers: [provideRouter([]), provideHttpClient(), { provide: ApiService, useValue: api }],
    });
    stopClock = startClock();
    store = TestBed.inject(ClusterStore);
    release = store.acquire();
    await vi.advanceTimersByTimeAsync(0);
  });

  afterEach(() => {
    release();
    stopClock();
    vi.unstubAllGlobals();
    vi.useRealTimers();
  });

  it('drops the live figures from its rows once the last sample is too old, and takes them back', () => {
    const socket = FakeSocket.opened[0];
    socket.send(Date.now());
    expect(store.stale()).toBe(false);
    expect(store.instanceRows()[0].cpuPercent).toBe(50);
    expect(store.nodes()[0].ramShare).toBe(0.4);

    vi.advanceTimersByTime(STALE_MS + 1000);
    expect(store.stale()).toBe(true);
    expect(store.instanceRows()[0]).toMatchObject({ live: null, cpuPercent: null, memoryUsed: null });
    expect(store.nodes()[0]).toMatchObject({ status: 'online', cpuShare: null, ramShare: null });
    // The totals stay for the greyed card, which says how old they are.
    expect(store.capacity().memoryUsed).toBe(40);
    expect(store.sampleAt()).toBe(Date.now() - STALE_MS - 1000);

    socket.send(Date.now());
    expect(store.stale()).toBe(false);
    expect(store.instanceRows()[0].cpuPercent).toBe(50);
  });

  it('counts a live sample from its arrival, whatever the server clock says', () => {
    FakeSocket.opened[0].send(Date.now() - 3600_000);
    expect(store.stale()).toBe(false);
    expect(store.instanceRows()[0].cpuPercent).toBe(50);
  });

  it('leaves a lost connection to the banner, and reads again when it is back', async () => {
    api.cluster.mockRejectedValueOnce(new HttpErrorResponse({ status: 0 }));
    await store.refresh();
    expect(store.error()).toBe('');
    expect(store.inventory()?.instances?.length).toBe(1);

    api.cluster.mockRejectedValueOnce(new HttpErrorResponse({ status: 503, error: { title: 'Incus could not be reached' } }));
    await store.refresh();
    expect(store.error()).toBe('Incus could not be reached');

    const reads = api.cluster.mock.calls.length;
    const connection = TestBed.inject(ConnectionService);
    connection.unreachable();
    connection.answered();
    TestBed.tick();
    expect(api.cluster.mock.calls.length).toBe(reads + 1);
  });
});
