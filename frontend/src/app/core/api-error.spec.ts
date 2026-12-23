import { apiErrorMessage, apiProblems, isUnreachable } from './api-error';
import { t } from './i18n';

/** Built with this realm's ArrayBuffer, as the browser's own responses are. */
function bytes(text: string): ArrayBuffer {
  const encoded = new TextEncoder().encode(text);
  const buffer = new ArrayBuffer(encoded.length);
  new Uint8Array(buffer).set(encoded);
  return buffer;
}

describe('apiErrorMessage', () => {
  it('reads RFC 7807: the title and the sentence that explains it', () => {
    const error = { error: { title: 'Plan is stale', detail: 'Plan again.' } };
    expect(apiErrorMessage(error, 'x')).toBe('Plan is stale: Plan again.');
    expect(apiErrorMessage({ error: { title: 'Forbidden' } }, 'x')).toBe('Forbidden');
  });

  it('never shows a proxy error page as prose', () => {
    expect(apiErrorMessage({ error: '<!doctype html><title>502</title>' }, 'fallo')).toBe('fallo');
  });

  it('reads the problem of a call that asked for bytes, which gets its error as bytes too', () => {
    const error = { status: 502, error: bytes('{"title": "Incus could not be reached", "detail": "timed out"}') };
    expect(apiErrorMessage(error, 'x')).toBe('Incus could not be reached: timed out');
    expect(apiErrorMessage({ status: 500, error: bytes('<html>oops</html>') }, 'fallo')).toBe('fallo');
  });

  it('says corral did not answer, never the refusal the caller would fall back to', () => {
    expect(apiErrorMessage({ status: 0, error: new ProgressEvent('error') }, 'Incus refused it.')).toBe(t().common.noAnswer);
    expect(apiErrorMessage({ status: 502, error: 'corral did not answer' }, 'Incus refused it.')).toBe(t().common.noAnswer);
  });

  it('lists a refused plan or manifest line by line', () => {
    const error = {
      error: {
        problems: ['secret(s) without a value: greeting', { path: 'spec', message: 'required' }],
      },
    };
    expect(apiProblems(error)).toEqual(['secret(s) without a value: greeting', 'spec: required']);
    expect(apiProblems({ error: {} })).toEqual([]);
  });
});

describe('isUnreachable', () => {
  it('is true with no response, and when a proxy answered for corral', () => {
    expect(isUnreachable({ status: 0 })).toBe(true);
    expect(isUnreachable({ status: 502, error: '<html>Bad Gateway</html>' })).toBe(true);
    expect(isUnreachable({ status: 504, error: bytes('<html>Gateway Timeout</html>') })).toBe(true);
  });

  it('is false when corral answered, as JSON or as the bytes of a download', () => {
    expect(isUnreachable({ status: 503, error: { title: 'Incus could not be reached' } })).toBe(false);
    expect(isUnreachable({ status: 502, error: bytes('{"title": "Incus could not be reached", "status": 502}') })).toBe(false);
    expect(isUnreachable({ status: 404, error: null })).toBe(false);
  });
});
