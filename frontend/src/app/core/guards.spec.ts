import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { ActivatedRouteSnapshot, RouterStateSnapshot, UrlTree, provideRouter } from '@angular/router';

import { guestGuard, signedInGuard } from './guards';

describe('the guards', () => {
  let backend: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [provideRouter([]), provideHttpClient(), provideHttpClientTesting()],
    });
    backend = TestBed.inject(HttpTestingController);
  });

  function run(guard: typeof signedInGuard) {
    return TestBed.runInInjectionContext(() =>
      guard({} as ActivatedRouteSnapshot, {} as RouterStateSnapshot),
    ) as Promise<boolean | UrlTree>;
  }

  it('sends an anonymous visitor to the sign-in form, after asking the server', async () => {
    const answer = run(signedInGuard);
    backend.expectOne('/api/v1/auth/me').flush({}, { status: 401, statusText: 'No' });
    const result = await answer;
    expect(result instanceof UrlTree && result.toString()).toBe('/login');
  });

  it('lets a session in, and keeps it out of the sign-in form', async () => {
    const answer = run(signedInGuard);
    backend
      .expectOne('/api/v1/auth/me')
      .flush({ principal: 'ana@HOME', role: 'viewer', method: 'session', csrf_token: 't' });
    expect(await answer).toBe(true);
    const guest = await run(guestGuard);
    expect(guest instanceof UrlTree && guest.toString()).toBe('/');
  });
});
