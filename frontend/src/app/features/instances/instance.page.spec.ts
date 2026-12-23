import { provideHttpClient } from '@angular/common/http';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { ApiService } from '../../core/api.service';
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
