import { HttpErrorResponse, HttpInterceptorFn } from '@angular/common/http';
import { inject } from '@angular/core';
import { catchError, throwError } from 'rxjs';

import { AuthService } from './auth.service';

const UNSAFE = new Set(['POST', 'PUT', 'PATCH', 'DELETE']);
/** A 401 from these is an answer, not an expired session. */
const SIGN_IN = ['/api/v1/auth/login', '/api/v1/auth/me', '/api/v1/auth/logout'];

/**
 * Writes carry the session's CSRF token (ADR 0011), and only to this origin: a relative
 * `/api/` path, never an absolute URL that merely contains it. A 401 elsewhere means the
 * session ended, and the panel goes back to the sign-in form. A 403 is a refusal (a role, a
 * CSRF check), never a reason to sign out.
 */
export const csrfInterceptor: HttpInterceptorFn = (req, next) => {
  const auth = inject(AuthService);
  const sameOrigin = req.url.startsWith('/api/');
  const token = auth.csrfToken();
  const outgoing =
    sameOrigin && UNSAFE.has(req.method) && token
      ? req.clone({ setHeaders: { 'X-CSRF-Token': token } })
      : req;
  return next(outgoing).pipe(
    catchError((error: unknown) => {
      if (
        error instanceof HttpErrorResponse &&
        error.status === 401 &&
        sameOrigin &&
        !SIGN_IN.some((path) => req.url.startsWith(path))
      ) {
        auth.expire();
      }
      return throwError(() => error);
    }),
  );
};
