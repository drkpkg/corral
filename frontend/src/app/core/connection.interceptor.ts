import { HttpEventType, HttpInterceptorFn } from '@angular/common/http';
import { inject } from '@angular/core';
import { tap } from 'rxjs';

import { isUnreachable } from './api-error';
import { ConnectionService } from './connection.service';

/** Tells ConnectionService, for every call to this origin's API, whether corral answered. */
export const connectionInterceptor: HttpInterceptorFn = (req, next) => {
  if (!req.url.startsWith('/api/')) {
    return next(req);
  }
  const connection = inject(ConnectionService);
  return next(req).pipe(
    tap({
      next: (event) => {
        if (event.type === HttpEventType.Response) {
          connection.answered();
        }
      },
      error: (error: unknown) => (isUnreachable(error) ? connection.unreachable() : connection.answered()),
    }),
  );
};
