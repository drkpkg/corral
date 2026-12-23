import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';

import { apiErrorMessage } from './api-error';
import { ApiService } from './api.service';
import { t } from './i18n';

describe('a call corral did not answer', () => {
  let api: ApiService;
  let backend: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({ providers: [provideHttpClient(), provideHttpClientTesting()] });
    api = TestBed.inject(ApiService);
    backend = TestBed.inject(HttpTestingController);
  });

  /** What a page would show, with the fallback its dialog uses for a refusal. */
  async function message(call: Promise<unknown>, url: string, answer: (url: string) => void): Promise<string> {
    answer(url);
    return call.then(() => '', (error: unknown) => apiErrorMessage(error, 'Incus refused it.'));
  }

  const dropped = (url: string) => backend.expectOne(url).error(new ProgressEvent('error'), { status: 0 });

  it('is unknown, not refused, when it was a change: the request may have arrived', async () => {
    const snapshot = '/api/v1/instances/default/web/snapshots/s1';
    expect(await message(api.snapshotDelete('default', 'web', 's1'), snapshot, dropped)).toBe(t().common.outcomeUnknown);
    expect(await message(api.snapshotDelete('default', 'web', 's1'), snapshot, (url) =>
      backend.expectOne(url).flush('<html>Bad Gateway</html>', { status: 502, statusText: 'Bad Gateway' }),
    )).toBe(t().common.outcomeUnknown);
  });

  it('is just unanswered when it was a read or a validation', async () => {
    expect(await message(api.cluster(), '/api/v1/cluster', dropped)).toBe(t().common.noAnswer);
    expect(await message(api.validate('name: shop'), '/api/v1/stacks/validate', dropped)).toBe(t().common.noAnswer);
  });

  it('keeps the refusal corral gave when it answered', async () => {
    expect(await message(api.snapshotDelete('default', 'web', 's1'), '/api/v1/instances/default/web/snapshots/s1', (url) =>
      backend.expectOne(url).flush({ title: 'Forbidden', status: 403 }, { status: 403, statusText: 'Forbidden' }),
    )).toBe('Forbidden');
  });
});
