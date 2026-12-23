import { HttpClient, provideHttpClient, withInterceptors } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';

import { connectionInterceptor } from './connection.interceptor';
import { ConnectionService } from './connection.service';

describe('the connection state', () => {
  let http: HttpClient;
  let backend: HttpTestingController;
  let connection: ConnectionService;

  beforeEach(() => {
    vi.useFakeTimers();
    TestBed.configureTestingModule({
      providers: [provideHttpClient(withInterceptors([connectionInterceptor])), provideHttpClientTesting()],
    });
    http = TestBed.inject(HttpClient);
    backend = TestBed.inject(HttpTestingController);
    connection = TestBed.inject(ConnectionService);
  });

  afterEach(() => vi.useRealTimers());

  function call(url = '/api/v1/cluster') {
    http.get(url).subscribe({ error: () => undefined });
    return backend.expectOne(url);
  }

  it('is lost when corral does not answer: no response, or a proxy answering for it', () => {
    call().error(new ProgressEvent('error'), { status: 0 });
    expect(connection.lost()).toBe(true);
    connection.answered();
    call().flush('<html>Bad Gateway</html>', { status: 502, statusText: 'Bad Gateway' });
    expect(connection.lost()).toBe(true);
  });

  it('is kept when corral answers with an error of its own', () => {
    call().flush({ title: 'Incus could not be reached', status: 503 }, { status: 503, statusText: 'Service Unavailable' });
    call().flush({ title: 'Not found', status: 404 }, { status: 404, statusText: 'Not Found' });
    expect(connection.lost()).toBe(false);
    expect(connection.lastAnswerAt()).not.toBeNull();
  });

  it('is kept when corral answers a download with an error: the problem arrives as bytes', () => {
    http.get('/api/v1/instances/default/web/files', { responseType: 'arraybuffer' }).subscribe({ error: () => undefined });
    const encoded = new TextEncoder().encode('{"title": "Incus could not be reached", "status": 502}');
    const problem = new ArrayBuffer(encoded.length);
    new Uint8Array(problem).set(encoded);
    backend.expectOne('/api/v1/instances/default/web/files').flush(problem, { status: 502, statusText: 'Bad Gateway' });
    expect(connection.lost()).toBe(false);
  });

  it('asks again by itself while lost, and counts the return so pages read again', () => {
    call().error(new ProgressEvent('error'), { status: 0 });
    vi.advanceTimersByTime(5000);
    backend.expectOne('/api/v1/auth/me').flush({ title: 'Not signed in', status: 401 }, { status: 401, statusText: 'Unauthorized' });
    expect(connection.lost()).toBe(false);
    expect(connection.restored()).toBe(1);
    vi.advanceTimersByTime(20000);
    backend.expectNone('/api/v1/auth/me');
  });
});
