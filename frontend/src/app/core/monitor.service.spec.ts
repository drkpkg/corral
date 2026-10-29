import { provideHttpClient } from '@angular/common/http';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { MonitorService } from './monitor.service';

class FakeSocket {
  static opened: FakeSocket[] = [];
  onopen: (() => void) | null = null;
  onmessage: ((event: { data: string }) => void) | null = null;
  onclose: ((event: { code: number }) => void) | null = null;
  closed = false;

  constructor(readonly url: string) {
    FakeSocket.opened.push(this);
  }

  close(): void {
    this.closed = true;
    this.onclose?.({ code: 1000 });
  }
}

describe('the monitor stream', () => {
  let hidden = false;

  beforeEach(() => {
    FakeSocket.opened = [];
    hidden = false;
    vi.stubGlobal('WebSocket', FakeSocket);
    vi.spyOn(document, 'hidden', 'get').mockImplementation(() => hidden);
    TestBed.configureTestingModule({ providers: [provideRouter([]), provideHttpClient()] });
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  function show(visible: boolean): void {
    hidden = !visible;
    document.dispatchEvent(new Event('visibilitychange'));
  }

  it('closes while the tab is hidden and reopens when it is shown', () => {
    const release = TestBed.inject(MonitorService).acquire();
    expect(FakeSocket.opened.length).toBe(1);
    show(false);
    expect(FakeSocket.opened[0].closed).toBe(true);
    expect(FakeSocket.opened.length).toBe(1);
    show(true);
    expect(FakeSocket.opened.length).toBe(2);
    release();
    expect(FakeSocket.opened[1].closed).toBe(true);
  });

  it('stays closed when shown again after the last page let it go', () => {
    const release = TestBed.inject(MonitorService).acquire();
    release();
    show(false);
    show(true);
    expect(FakeSocket.opened.length).toBe(1);
  });
});
