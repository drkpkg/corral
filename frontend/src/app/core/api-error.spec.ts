import { apiErrorMessage, apiProblems } from './api-error';

describe('apiErrorMessage', () => {
  it('reads RFC 7807: the title and the sentence that explains it', () => {
    const error = { error: { title: 'Plan is stale', detail: 'Plan again.' } };
    expect(apiErrorMessage(error, 'x')).toBe('Plan is stale: Plan again.');
    expect(apiErrorMessage({ error: { title: 'Forbidden' } }, 'x')).toBe('Forbidden');
  });

  it('never shows a proxy error page as prose', () => {
    expect(apiErrorMessage({ error: '<!doctype html><title>502</title>' }, 'fallo')).toBe('fallo');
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
