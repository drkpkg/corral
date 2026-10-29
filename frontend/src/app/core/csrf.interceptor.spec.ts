import { HttpClient, provideHttpClient, withInterceptors } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { AuthService } from './auth.service';
import { csrfInterceptor } from './csrf.interceptor';

describe('csrfInterceptor', () => {
  let http: HttpClient;
  let backend: HttpTestingController;
  let auth: AuthService;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        provideHttpClient(withInterceptors([csrfInterceptor])),
        provideHttpClientTesting(),
      ],
    });
    http = TestBed.inject(HttpClient);
    backend = TestBed.inject(HttpTestingController);
    auth = TestBed.inject(AuthService);
    auth.me.set({ principal: 'ana@HOME', role: 'operator', method: 'session', csrf_token: 'tok' });
  });

  afterEach(() => backend.verify());

  it('puts the token on writes to this origin', () => {
    http.post('/api/v1/stacks/validate', {}).subscribe();
    expect(backend.expectOne('/api/v1/stacks/validate').request.headers.get('X-CSRF-Token')).toBe(
      'tok',
    );
  });

  it('leaves reads alone', () => {
    http.get('/api/v1/stacks').subscribe();
    expect(backend.expectOne('/api/v1/stacks').request.headers.has('X-CSRF-Token')).toBe(false);
  });

  it('never sends the token to another origin', () => {
    http.post('https://elsewhere.example/api/v1/x', {}).subscribe();
    const request = backend.expectOne('https://elsewhere.example/api/v1/x').request;
    expect(request.headers.has('X-CSRF-Token')).toBe(false);
  });

  it('signs out on a 401 from the API, not on a refused sign-in or a 403', () => {
    const expire = vi.spyOn(auth, 'expire').mockImplementation(() => undefined);
    http.post('/api/v1/auth/login', {}).subscribe({ error: () => undefined });
    backend.expectOne('/api/v1/auth/login').flush({}, { status: 401, statusText: 'No' });
    http.get('/api/v1/stacks').subscribe({ error: () => undefined });
    backend.expectOne('/api/v1/stacks').flush({}, { status: 403, statusText: 'No' });
    expect(expire).not.toHaveBeenCalled();
    http.get('/api/v1/stacks').subscribe({ error: () => undefined });
    backend.expectOne('/api/v1/stacks').flush({}, { status: 401, statusText: 'No' });
    expect(expire).toHaveBeenCalledOnce();
  });
});
